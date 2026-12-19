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
from typing import Annotated, Any, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr

from whyb_shared.events import CallDirection, Speaker
from whyb_shared.loop_places import LoopPlace
from whyb_shared.speech_stops import SpeechRules, SpeechStop

#: The loop's routes on the API.
SESSIONS_PATH: Final = "/v1/worker/voice"
#: Where the loop's delay measure asks for a session (`apps/api/worker/voice_measure.py`).
MEASURE_PATH: Final = f"{SESSIONS_PATH}/measure"

#: Strict for whoever WRITES one of these, so a misspelt field fails where it was written. Whoever
#: RECEIVES one validates with `extra="ignore"`: the loop and the API are deployed apart, and a
#: field only one of them knows must not cost a call or its report.
_STRICT = ConfigDict(extra="forbid")

CarrierName = Literal["plivo", "exotel"]
SpeechProvider = Literal["sarvam", "cartesia", "gnani"]
#: What a loop that does not say can speak with (`OpenSession.voices`).
VOICES_BEFORE_GNANI: Final[tuple[str, ...]] = ("sarvam", "cartesia")

_Ref = Annotated[str, Field(min_length=1, max_length=200)]
_Phone = Annotated[str, Field(max_length=32)]


class CarrierSignature(BaseModel):
    """What the carrier sent with its request to open the stream, for the API to check against the
    carrier's own key, which the loop does not hold. The headers are Plivo's
    (`packages/shared/src/whyb_shared/plivo_signature.py`)."""

    model_config = _STRICT

    #: The stream address's query exactly as it arrived; the API puts its own base before it.
    query: str = Field(default="", max_length=4096)
    nonce: str = Field(default="", max_length=256)
    signature: str = Field(default="", max_length=1024)
    main_signature: str = Field(default="", max_length=1024)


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
    #: This loop tells us before it closes a stream itself, so one that closes without a word has
    #: lost its caller. False from a build that never says so: all its streams close that way.
    announces: bool = False
    #: Set by a loop that sees the carrier's own request, which is our own server; Pipecat Cloud's
    #: gateway hands the bot a socket of its own. Set, it must check out, or no call is opened.
    carrier_signature: CarrierSignature | None = None
    #: Where this loop runs, and its copy of this package (`loop_places.shared_build`). Empty from
    #: a loop older than the question.
    place: LoopPlace | None = None
    build: str = Field(default="", max_length=64)
    #: The providers this loop has voices for. The loop and the API are deployed apart, and a
    #: session with a voice the loop never heard of would fail to open, so it is given another.
    voices: list[str] = Field(default_factory=lambda: list(VOICES_BEFORE_GNANI), max_length=20)


class HearingConfig(BaseModel):
    model_config = _STRICT

    provider: Literal["sarvam"] = "sarvam"
    model: str
    #: BCP-47; None lets the recogniser decide, which a many-language agent needs.
    language: str | None
    keyterms: list[str] = Field(default_factory=list, max_length=50)
    #: The quiet that ends the caller's turn.
    silence_ms: int = Field(ge=100, le=3000)
    #: How sure the recogniser must be that a sound is speech, and how long it must last; None
    #: leaves its own.
    threshold: float | None = Field(default=None, ge=0, le=1)
    min_speech_ms: int | None = Field(default=None, ge=50, le=1000)


#: More than Ops > How agents speak lets anybody save for one of these, over every list they are
#: made of (`apps/api/ops/call_words_routes.MAX_LIST_ITEMS`): one word too many ends every call.
_WORDS_MAX: Final = 2500


class TurnTaking(BaseModel):
    """How the loop knows the caller has finished, and a listener's word from an interruption.
    The words come with the session so that one the founder edits reaches the next call."""

    model_config = _STRICT

    #: `timer`: the quiet alone ends a turn. `ear`: it waits through a pause in the middle of a
    #: sentence or of a number. `check`: as `ear`, and the model is asked when the words cannot say.
    mode: Literal["timer", "ear", "check"] = "ear"
    #: Ask the model as the caller falls quiet, before the final words are in. The answer is held
    #: until they are, and thrown away when they differ.
    early_answers: bool = True
    #: The longest wait for a caller who stopped in the middle of a sentence.
    unfinished_wait_ms: int = Field(default=1200, ge=0, le=5000)
    #: The same in the middle of a phone number.
    number_wait_ms: int = Field(default=2500, ge=0, le=8000)
    #: A sound that goes on this long without a new word is a noise, and the caller is done.
    noise_wait_ms: int = Field(default=2000, ge=500, le=10_000)
    #: Said while the agent speaks, these only show that the person is listening.
    listening: list[str] = Field(default_factory=list, max_length=_WORDS_MAX)
    #: These stop the agent at once, however few words it takes to interrupt it.
    stop: list[str] = Field(default_factory=list, max_length=_WORDS_MAX)
    #: A sentence that ends on one of these has more to come.
    more_to_come: list[str] = Field(default_factory=list, max_length=_WORDS_MAX)
    #: Digits as they are said.
    digits: list[str] = Field(default_factory=list, max_length=_WORDS_MAX)
    #: A pattern found in a line of the agent's that asks for a phone number.
    number_question: str = Field(default="", max_length=4000)
    #: Said before a digit to say it two or three times ("double nine").
    twice: list[str] = Field(default_factory=list, max_length=_WORDS_MAX)
    thrice: list[str] = Field(default_factory=list, max_length=_WORDS_MAX)
    #: Keys pressed on the phone are one answer once no other key comes for this long, or at `#`.
    keypad_wait_ms: int = Field(default=2000, ge=500, le=10_000)
    #: With `early_answers`: ask the model once the line itself has been this quiet, before the
    #: recogniser's own pause is over, and again when the words change after that. 0 waits for the
    #: pause.
    ask_after_quiet_ms: int = Field(default=0, ge=0, le=1000)


class ThinkingConfig(BaseModel):
    model_config = _STRICT

    model: str
    temperature: float = Field(ge=0, le=2)
    max_tokens: int = Field(ge=50, le=4000)
    #: With no word of an answer by now the same question is asked again beside the first, and the
    #: one that speaks first is said. 0, which an API that does not say means, never.
    second_after_ms: int = Field(default=0, ge=0, le=3000)
    #: The most of those for each hundred answers, over the whole process.
    second_share_pct: int = Field(default=25, ge=0, le=100)
    #: Another model of the same key, asked in the first one's place where it is slow or fails.
    #: None asks the same model.
    second_model: str | None = None


class StandInVoice(BaseModel):
    """The Sarvam voice that speaks when the agent's own cannot."""

    model_config = _STRICT

    model: str
    voice: str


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
    #: The other languages the agent speaks. A reply in the letters of one of them is spoken as it.
    other_languages: list[str] = Field(default_factory=list, max_length=20)
    #: Whose way of reading digits, dates and amounts, when it is not the language's own (Cartesia).
    read_numbers_as: str | None = None
    #: None leaves the loop its own (`voice_lines.stand_in_voice`).
    stand_in: StandInVoice | None = None


class SessionKeys(BaseModel):
    """The provider keys this one call runs on."""

    model_config = _STRICT

    sarvam: SecretStr
    google: SecretStr
    cartesia: SecretStr | None = None
    gnani: SecretStr | None = None


#: What the loop itself lets an agent do on the line. The last is the name Bolna's adapter gives
#: the same tool, so a script that mentions it means one thing on either engine.
END_CALL: Final = "end_call"
VOICEMAIL: Final = "voicemail_reached"
HAND_OVER: Final = "transfer_call_to_team"
#: What the model is told of the first, on a call and in the practice chat.
END_CALL_ASK: Final = (
    "Hang up. Call it in the same reply as your goodbye, once the person has what they need or "
    "asks to stop. Never call it without a goodbye."
)
#: What it is answered when it hangs up without one.
END_CALL_NO_GOODBYE: Final = "Say a short goodbye now. The line closes after it."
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
    #: Said while it runs, when the tool may take longer than a breath. A waiting line: in the
    #: transcript, and not among the model's own words.
    say_before: str | None = None


class HandOver(BaseModel):
    """A person on duty who can take the call, and what the agent says first."""

    model_config = _STRICT

    trigger: str
    say_before: str


#: The hand-over tool's one parameter: what the caller wants, for the person who takes the call.
#: English because the voice that says it to them on a warm hand-over speaks no Indian language.
HAND_OVER_REASON: Final = "reason"
HAND_OVER_REASON_ASK: Final = (
    "One short sentence in English for the person who takes the call: what the caller wants. "
    "No phone numbers or other numbers the caller gave."
)
MAX_HAND_OVER_REASON: Final = 400


class HandOverAsk(BaseModel):
    """What the loop sends when it asks for a caller to be put through. A loop built before the
    reason sends nothing, which reads as none."""

    model_config = ConfigDict(extra="ignore")

    reason: str = Field(default="", max_length=MAX_HAND_OVER_REASON)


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
    #: The quiet after one filler before the next.
    filler_repeat_ms: int = Field(default=2500, ge=500, le=20_000)
    #: How long after the caller's last sound a filler covers a turn in which something is looked
    #: up, which takes the model twice. None, or longer than `filler_after_ms` makes it, waits as
    #: any other turn does.
    lookup_filler_after_ms: int | None = Field(default=None, ge=500, le=10_000)
    leave_on_voicemail: bool = False
    #: With `leave_on_voicemail`, the opening (and the notices in it) is held until the other side
    #: is known to be a person, so a mailbox never records it. Off, the model alone decides.
    voicemail_hold_opening: bool = True
    #: The quiet after the other side's words before they are judged a person or a machine.
    voicemail_quiet_ms: int = Field(default=1000, ge=300, le=5000)
    #: A mailbox gets a message: the opening, then a sentence of the model's on why we called. Off,
    #: the line is closed as soon as a mailbox is heard.
    voicemail_message: bool = False
    #: The quiet after a mailbox greeting before the message, so it is recorded after the tone.
    voicemail_message_wait_ms: int = Field(default=2000, ge=500, le=10_000)
    #: The quiet after a goodbye in which the caller may still say something.
    goodbye_wait_ms: int = Field(default=1500, ge=500, le=10_000)
    #: A nudge is a question, so the line is not closed on silence sooner than this after one.
    nudge_answer_ms: int = Field(default=4000, ge=1000, le=20_000)
    #: How long before the limit the model is told to finish.
    wrap_up_s: int = Field(default=30, ge=10, le=120)
    #: A question nobody answered is asked once more after this quiet; None never.
    reask_after_ms: int | None = Field(default=None, ge=500, le=30_000)
    background_sound: Literal["office", "office-quiet"] | None = None
    background_volume_pct: int = Field(default=15, ge=0, le=100)


class LoopTuning(BaseModel):
    """How the loop's own machinery is tuned: the console's settings, so a value can be changed for
    the next call without a new image."""

    model_config = _STRICT

    #: An answer asked for early is given up when the turn has not ended by then.
    speculation_timeout_ms: int = Field(default=5000, ge=500, le=30_000)
    #: A call with no speech either way for this long is ended; 0 never.
    idle_seconds: int = Field(default=300, ge=0, le=7200)
    #: A call whose frames stop moving for this long is reported stalled; 0 never.
    heartbeat_seconds: int = Field(default=10, ge=0, le=600)
    #: A voice of another company's that fails is replaced by a stand-in Sarvam voice for the rest
    #: of the call, rather than the call ending.
    voice_failover: bool = True
    #: A Gnani voice that has made no sound by then is taken over by the stand-in.
    first_sound_ms: int = Field(default=1200, ge=300, le=5000)


class ReportedTurn(BaseModel):
    model_config = _STRICT

    speaker: Speaker
    text: str = Field(max_length=8000)
    start_ms: int = Field(ge=0)
    end_ms: int | None = None


#: What one tool answer is kept to: whole for a booking or a lookup, bounded for one that returned
#: a page.
TOOL_ANSWER_MAX: Final = 4000


class ToolRun(BaseModel):
    """A business tool the agent used and what it answered, as the model was given it. Kept with
    the turns so a conversation that goes on in another process knows what was already done."""

    model_config = _STRICT

    name: str = Field(max_length=64)
    #: When the answer came, on the part's own clock like the turns.
    at_ms: int = Field(ge=0)
    #: The answer as JSON text.
    answer: str = Field(max_length=TOOL_ANSWER_MAX)


class CameBack(BaseModel):
    """The caller was put through and nobody picked up, or the line between them and the loop broke:
    the call goes on where it was."""

    model_config = _STRICT

    #: What was said before, on the call's clock.
    turns: list[ReportedTurn] = Field(default_factory=list, max_length=2000)
    #: The tools used before, on the call's clock.
    tool_runs: list[ToolRun] = Field(default_factory=list, max_length=200)
    #: What the model is told happened, and what to do about it.
    note: str
    #: How far into the call this part begins.
    began_ms: int = Field(ge=0)
    #: Where the audio so far is read, so the call's one recording is put back whole.
    recording_so_far: SecretStr | None = None


#: More than an agent's script and its business's list may teach together, and the two names.
NAMES_MAX: Final = 200


class OpeningSound(BaseModel):
    """The opening as sound, made before the call in the agent's own voice, so nobody waits for a
    voice to say it. The loop plays it only when `text` is what it was about to say and it can
    read the sound; otherwise it speaks the opening as if this were not here. The formats are plain
    strings for that reason: one a newer API sends must not cost an older loop the call."""

    model_config = _STRICT

    #: Word for word what was spoken, the notices in it included.
    text: str
    language: str
    encoding: str
    sample_rate: int
    #: Base64.
    sound: str = Field(repr=False)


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
    #: None when it is spoken live.
    opening: OpeningSound | None = None
    hearing: HearingConfig
    thinking: ThinkingConfig
    speaking: SpeakingConfig
    keys: SessionKeys
    turn_taking: TurnTaking = Field(default_factory=TurnTaking)
    tools: list[SessionTool] = Field(default_factory=list, max_length=20)
    hand_over: HandOver | None = None
    manners: CallManners
    #: What the loop says on its own account: by each language the agent speaks, then by
    #: `voice_lines.LineKey`.
    own_lines: dict[str, dict[str, str]] = Field(default_factory=dict, max_length=20)
    #: Where the call's audio is put when it ends; None when the call is not recorded.
    recording_url: SecretStr | None = None
    #: Which time on the line this is, from 0, given back on the report.
    part: int = Field(default=0, ge=0)
    came_back: CameBack | None = None
    #: A stream that closes without our API being told is connected again, so a loop that must stop
    #: can leave its callers to the next one instead of saying goodbye.
    comes_back: bool = False
    loop: LoopTuning = Field(default_factory=LoopTuning)
    #: Which call mistakes are stopped before the caller hears them, and the script's small steps.
    speech: SpeechRules = Field(default_factory=SpeechRules)
    #: The entries of `call_words.json` edited on Ops > How agents speak, as they stand now: the
    #: loop's image holds only the shipped file. Empty when none is edited; None from an API that
    #: does not send them, and the loop then keeps what it has.
    edited_words: dict[str, Any] | None = None
    #: The textbook words swapped for everyday ones in speech, by language, as they stand on Ops >
    #: How agents speak: only the swaps marked right in any sentence. Read by loops built before
    #: `speech_swaps`, which carry out whatever is here; a newer one does not read it, because an
    #: API older than the marks puts every swap in it.
    word_swaps: dict[str, list[tuple[str, str]]] = Field(default_factory=dict, max_length=20)
    #: The same, for a loop that knows of it. None from an older API: the loop then keeps the
    #: marks of its own image. A language not named here keeps the image's own list.
    speech_swaps: dict[str, list[tuple[str, str]]] | None = Field(default=None, max_length=20)
    #: (name as written, how it is said): what the business taught its voices, then the business's
    #: and the agent's own names as they are, which no rule for other words may change.
    said_names: list[tuple[str, str]] = Field(default_factory=list, max_length=NAMES_MAX)


class MeasureRequest(BaseModel):
    """The voice the loop's delay measure wants a session for. Nothing given is the voice a new
    agent of the platform's default language gets."""

    model_config = _STRICT

    rung: Literal["clear", "studio"] | None = None
    #: Our catalogue id of a voice clients are offered.
    voice_id: str | None = Field(default=None, max_length=200)
    language: str | None = Field(default=None, max_length=16, pattern=r"^[a-z]{2}-[A-Z]{2}$")
    #: The session with every tool an agent can hold, for the check of the request's shape
    #: (`voice_worker/shapes`). None, and not False, so an API from before it is never sent it.
    tools: Literal[True] | None = None


#: The most the founder's edited word lists may add to a session, as JSON. The whole shipped file is
#: about 200,000 characters, and a session is fetched while the caller listens to it ring.
EDITED_WORDS_MAX: Final = 300_000
#: The most swaps sent for one language; Telugu, the longest list, ships 110.
SWAPS_MAX: Final = 1000


class RefusedSession(BaseModel):
    """A call no agent may take (no credit, no agent, a paused line). The loop hangs up."""

    model_config = _STRICT

    refused: Literal[True] = True
    reason: str


class TurnTiming(BaseModel):
    """Where the time of one reply went, each in milliseconds from the caller's last sound. A step
    that did not happen is None."""

    model_config = _STRICT

    turn: int = Field(ge=0)
    #: The caller's last sound, on this part's clock.
    caller_stopped_ms: int | None = None
    #: Their final words arrived.
    heard_ms: int | None = None
    #: The turn was taken as over.
    decided_ms: int | None = None
    #: The model was asked. Before `decided_ms` when it was asked early.
    asked_ms: int | None = None
    first_token_ms: int | None = None
    #: The answer's first sentence went to the voice.
    first_sentence_ms: int | None = None
    #: The first sound of any kind.
    first_audio_ms: int | None = None
    #: The first sound of the answer itself.
    answer_audio_ms: int | None = None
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
    #: Characters said by the stand-in voice after the agent's own failed (`spoken_characters`
    #: holds none of them): another provider on another price, metered as its own leg.
    stand_in_characters: int = Field(default=0, ge=0)
    #: What `CallReport.second_model` used (the counts above hold none of it): another model on
    #: another price, metered as its own leg.
    second_model_input_tokens: int = Field(default=0, ge=0)
    second_model_cached_tokens: int = Field(default=0, ge=0)
    second_model_output_tokens: int = Field(default=0, ge=0)


class ServiceTiming(BaseModel):
    """How long one provider took over the call, as Pipecat measured it for itself: beside the
    loop's own `TurnTiming`, to tell a slow provider from slow handling between them."""

    model_config = _STRICT

    part: Literal["hearing", "thinking", "speaking"]
    #: `ttfb`: from the request to the provider's first answer. `processing`: the whole of it.
    measure: Literal["ttfb", "processing"]
    count: int = Field(ge=1)
    median_ms: int = Field(ge=0)
    p90_ms: int = Field(ge=0)
    max_ms: int = Field(ge=0)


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


class FirstWord(BaseModel):
    """What happened before the agent's first word, each in milliseconds from the carrier's stream
    reaching the loop. A step that did not happen is None."""

    model_config = _STRICT

    #: How long the process had been up when the stream reached it. Less than the caller had already
    #: waited means it was started for this call.
    process_ms: int = Field(ge=0)
    #: Our API was asked for the call's session, and had answered.
    asked_ms: int | None = Field(default=None, ge=0)
    opened_ms: int | None = Field(default=None, ge=0)
    #: The pipeline ran, so the agent could begin.
    ready_ms: int | None = Field(default=None, ge=0)
    first_sound_ms: int | None = Field(default=None, ge=0)
    #: The opening was held for the person to speak first or for the mailbox check, so the time to
    #: the first sound is mostly theirs.
    held: bool = False
    #: The opening was played as it was made before the call (`VoiceSession.opening`).
    made_ahead: bool = False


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
    tool_runs: list[ToolRun] = Field(default_factory=list, max_length=200)
    timings: list[TurnTiming] = Field(default_factory=list, max_length=2000)
    spend: CallSpend = Field(default_factory=CallSpend)
    #: Only of the stream that first answered the call. None from a loop that does not time it.
    first_word: FirstWord | None = None
    interruptions: int = Field(default=0, ge=0)
    #: A provider that failed during the call, by what it does; never its message.
    failed_provider: Literal["hearing", "thinking", "speaking", ""] = ""
    recorded: bool = False
    #: The stream ended without the loop having ended it: the caller hung up, or the line between
    #: them broke, which the loop cannot tell apart.
    cut_off: bool = False
    #: `VoiceSession.part`. Times are on this part's own clock.
    part: int = Field(default=0, ge=0)
    #: Why `failed_provider` failed, as Pipecat classes it (`pipecat.utils.errors.ErrorCategory`
    #: values: `authentication`, `quota`, `connectivity`, ...); empty when unknown or none failed.
    #: A string, so a class a newer Pipecat adds never costs the report.
    failure_category: str = Field(default="", max_length=40, pattern=r"^[a-z_]*$")
    service_timings: list[ServiceTiming] = Field(default_factory=list, max_length=12)
    #: What the providers' own services counted, to check `spend` against. None when nothing was.
    service_spend: CallSpend | None = None
    #: The part of `spend` asked of a provider directly, outside the Pipecat services whose
    #: metrics make `service_spend`: the turn check and the mailbox check (`Thinking.answer_once`)
    #: and a last line said over plain HTTP. The call is costed on the whole of `spend`; only the
    #: check against `service_spend` takes this off. None from a loop that predates it.
    side_spend: CallSpend | None = None
    #: On a call we placed and checked: whether a person or a machine answered.
    answered_by: Literal["person", "machine", ""] = ""
    #: Keys the caller pressed during the call, counted and never listed.
    keypad_entries: int = Field(default=0, ge=0)
    #: Why the agent's own voice gave way to the stand-in during the call, in the loop's word for
    #: it (`key`, `busy`, `refused`, `slow`, `error`, `lost`); empty when it did not. A string, so
    #: a word a newer loop adds never costs the report.
    stand_in_why: str = Field(default="", max_length=40, pattern=r"^[a-z_]*$")
    #: What of the loop's own broke, on a call that ended `provider_failed` with no provider named:
    #: an exception's class or `setup_timeout`, never its message.
    broke: str = Field(default="", max_length=80, pattern=r"^\w*$")
    #: Did the caller hear the agent, the loop's own last line about a failure left out? None from
    #: a loop that predates it.
    agent_spoke: bool | None = None
    #: The agent had a tool that looks something up. None from a loop that predates it.
    could_look_up: bool | None = None
    #: The mistakes stopped before the caller heard them, by kind and how.
    speech_stops: list[SpeechStop] = Field(default_factory=list, max_length=200)
    #: How often the model was asked a second time because nothing sayable was left, and how often
    #: that answer was the one said.
    second_answers_asked: int = Field(default=0, ge=0)
    second_answers_said: int = Field(default=0, ge=0)
    #: How often the model was asked again because it was slow or failed, how often that answer came
    #: first, and the other model it was asked of; empty when it was the same one.
    second_requests: int = Field(default=0, ge=0)
    second_requests_won: int = Field(default=0, ge=0)
    second_model: str = Field(default="", max_length=100)
    #: The thinking lines said on the call, each once: the client's own lines, which are in the
    #: turns and are no habit of the agent's.
    fillers: list[Annotated[str, Field(max_length=500)]] = Field(
        default_factory=list, max_length=20
    )
    #: Sound of the caller's left out because it had waited for our loop: about how long they were
    #: connected before anybody heard them, when that was over five seconds. 0 otherwise, and from a
    #: loop older than the count.
    stale_audio_ms: int = Field(default=0, ge=0)


__all__ = [
    "EDITED_WORDS_MAX",
    "END_CALL",
    "END_CALL_ASK",
    "END_CALL_NO_GOODBYE",
    "HAND_OVER",
    "HAND_OVER_REASON",
    "HAND_OVER_REASON_ASK",
    "LINE_TOOLS",
    "MAX_HAND_OVER_REASON",
    "MEASURE_PATH",
    "NAMES_MAX",
    "SESSIONS_PATH",
    "SWAPS_MAX",
    "TOOL_ANSWER_MAX",
    "VOICEMAIL",
    "CallManners",
    "CallReport",
    "CallSpend",
    "CameBack",
    "CarrierName",
    "CarrierSignature",
    "EndReason",
    "FirstWord",
    "HandOver",
    "HandOverAsk",
    "HearingConfig",
    "LoopTuning",
    "MeasureRequest",
    "OpenSession",
    "OpeningSound",
    "RefusedSession",
    "ReportedTurn",
    "ServiceTiming",
    "SessionKeys",
    "SessionTool",
    "SpeakingConfig",
    "SpeechProvider",
    "StandInVoice",
    "ThinkingConfig",
    "ToolRun",
    "TurnTaking",
    "TurnTiming",
    "VoiceSession",
]
