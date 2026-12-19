"""Hearing, thinking and speaking: Pipecat's services for our providers, made fit for a phone.

Built from `own-loop-findings/2026-12-02/sarvam/pipecat-production-guide.md` (Sarvam's VAD
drives the turns, `stream_type="fast"`, 8 kHz throughout, the smallest speech buffer) and
pipecat-ai 1.18.0's source, whose methods are overridden here by name. What each subclass adds
is one of: the count of what the provider bills for, and a wait a caller would have heard.
"""

from __future__ import annotations

import asyncio
import base64
import io
import json
import time
import wave
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import suppress
from dataclasses import dataclass
from functools import cache
from typing import Any, Final

import aiohttp
import google.genai as genai
import httpx
import numpy as np
from google.genai.types import GenerateContentConfig, HttpOptions
from loguru import logger
from pipecat.frames.frames import (
    AggregatedTextFrame,
    Frame,
    InterruptionFrame,
    LLMTextFrame,
    TTSAudioRawFrame,
    TTSSpeakFrame,
    TTSStoppedFrame,
)
from pipecat.metrics.metrics import LLMTokenUsage
from pipecat.pipeline.service_switcher import ServiceSwitcher, ServiceSwitcherStrategyFailover
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.frame_processor import FrameDirection, FrameProcessorSetup
from pipecat.services.cartesia.tts import CartesiaTTSService, GenerationConfig
from pipecat.services.google.llm import GoogleLLMService
from pipecat.services.google.utils import GEMINI_API_VERSION, _thinking_default
from pipecat.services.sarvam.stt import SarvamRealtimeSTTService
from pipecat.services.sarvam.tts import SarvamTTSService
from pipecat.services.tts_service import TTSService
from websockets.protocol import State
from whyb_shared import gnani_speech
from whyb_shared.voice_session import HearingConfig, SpeakingConfig, VoiceSession

from voice_worker.gemini_turns import Asking, GeminiTurns, Plan
from voice_worker.ledger import STAND_IN_VOICE, CallLedger, Kind
from voice_worker.letters import ReplyLanguage, language_of
from voice_worker.lines import stand_in_voice
from voice_worker.settings import BYTES_PER_SECOND, SAMPLE_RATE, WorkerSettings
from voice_worker.tls import shared_tls as _tls
from voice_worker.voice_links import GnaniLink, SarvamLink

#: A dropped provider socket is reopened at once; these are the waits after a failed try.
#: Pipecat's own start at four seconds, which on a phone is a dead line.
#: The close is short because a hang-up passes through every provider's socket before it
#: reaches the carrier's, and a voice in mid-sentence does not answer a close.
_SOCKET: Final = {
    "reconnect_backoff_min_wait": 0.3,
    "reconnect_backoff_max_wait": 1.5,
    "ws_close_timeout": 0.3,
}
_REOPEN_WAIT_S: Final = 3.0
#: A provider that has not taken a socket by then is tried again rather than waited for.
_OPEN_WITHIN_S: Final = 4.0
#: What the caller says while the hearing socket is down is kept this long and heard after it.
_OUTAGE_AUDIO_BYTES: Final = BYTES_PER_SECOND * 8
#: A turn taken for a language the agent does not speak is heard again in the one the call is in.
#: The answer waits for it, so it gets this long, and a turn longer than `_HEARD_AGAIN_BYTES` is
#: left as it was heard: it is short ones that are taken for another language.
_HEARD_AGAIN_S: Final = 1.5
_HEARD_AGAIN_BYTES: Final = BYTES_PER_SECOND * 10
#: Sarvam says that speech began once it has lasted a while (`min_speech_duration_ms`), so what is
#: kept of a turn begins this much before.
_BEFORE_SPEECH_BYTES: Final = BYTES_PER_SECOND
#: A reply whose first words have not come by now is asked for again, unless it already was beside
#: the first (`gemini_turns`); none by `NEXT_WORDS_S` after that and it is lost. Every later piece
#: has `NEXT_WORDS_S` from the one before.
FIRST_WORDS_S: Final = 3.0
NEXT_WORDS_S: Final = 4.0
#: No sound for this long and the voice has finished, or failed if there was none at all.
_VOICE_QUIET_S: Final = 3.0
#: The least text Sarvam gathers before it speaks (`sarvam/text-to-speech_web-socket.md`).
_SARVAM_MIN_BUFFER: Final = 30
#: The most it speaks in one go, its own default.
_SARVAM_MAX_CHUNK: Final = 150
#: `sarvam/text-to-speech_web-socket.md`, "config": pace and loudness.
_SARVAM_SPEED: Final = (0.5, 2.0)
_SARVAM_VOLUME: Final = (0.1, 2.5)
#: `generation_config` speed and volume: "Valid values are between [0.6, 1.5]" and "[0.5, 2.0]
#: inclusive" (`own-loop-findings/2026-12-02/cartesia/tts-websocket.md:448-456`; the same in
#: `2026-12-11/pipecat-docs/api-reference/server/services/tts/cartesia.md:178-179`).
_CARTESIA_SPEED: Final = (0.6, 1.5)
_CARTESIA_VOLUME: Final = (0.5, 2.0)
#: The version `cartesia/tts-bytes.md` requires on every request.
_CARTESIA_VERSION: Final = "2026-08-14"
#: A voice's sound begins with a moment of nothing. Anything quieter than this is nothing (-50 dB),
#: and this much is kept in front of the first that is not, for a soft first consonant.
_SILENT_BELOW: Final = 100
_KEPT_BYTES: Final = BYTES_PER_SECOND * 30 // 1000
#: Whether a caller has finished, asked about the last few of their words and the agent's line.
_FINISHED_QUESTION: Final = (
    "You hear one side of a phone call through speech recognition, in any Indian language or "
    "English. Say whether the caller has finished their turn. Finished means it can be answered: "
    "one word can be a whole answer, and so can a question or a correction. Not finished means "
    "they stopped in the middle: the last words leave a phrase open, a list or a number is not "
    "complete, or they asked the agent to wait. Answer with one word, FINISHED or MORE."
)
_FINISHED_CHARS: Final = 600
LAST_WORDS_TIMEOUT_S: Final = 4.0


def warm_tls() -> None:
    _tls()


class _OwnSocket:
    """A service whose socket is opened with the process's certificate store and, when the call
    begins, beside the rest of the pipeline.

    Pipecat's services open theirs inside `setup`, and the StartFrame waits there, so nothing is
    said until the slowest of them is open: the spare voice nobody has asked for held the opening
    back as long as the agent's own. Here `setup` returns at once. What needs the socket waits for
    it: the hearing keeps what is said meanwhile (`Hearing.run_stt`), a voice waits before its
    first words (`_Accounted._socket_settled`)."""

    _connecting: asyncio.Task[None] | None = None
    _connects_aside = False

    async def _websocket_connect(self, uri: str, **kwargs: Any) -> Any:
        if uri.startswith("wss://"):
            kwargs.setdefault("ssl", _tls())
        kwargs.setdefault("open_timeout", _OPEN_WITHIN_S)
        return await super()._websocket_connect(uri, **kwargs)  # type: ignore[misc]

    async def setup(self, setup: FrameProcessorSetup) -> None:
        self._connects_aside = True
        try:
            await super().setup(setup)  # type: ignore[misc]
        finally:
            self._connects_aside = False

    async def _connect(self) -> None:
        if not self._connects_aside:
            await super()._connect()  # type: ignore[misc]
            return
        self._connects_aside = False
        self._connecting = self.create_task(self._connect(), "connect")  # type: ignore[attr-defined]

    async def _connected_once(self) -> None:
        """Until the first try to open the socket is over, however it went."""
        if self._connecting is not None:
            await asyncio.wait({self._connecting})

    async def _disconnect(self) -> None:
        task, self._connecting = self._connecting, None
        if task is not None and not task.done():
            await self.cancel_task(task)  # type: ignore[attr-defined]
        await super()._disconnect()  # type: ignore[misc]


# -- hearing ------------------------------------------------------------------------------


class Hearing(_OwnSocket, SarvamRealtimeSTTService):  # type: ignore[misc]
    """`again`: how a turn is heard once more when the recogniser, left to find the language
    itself, finds one the agent does not speak: the languages it does, the first of them its own,
    and the address. Sarvam takes one language or `auto`, never a list, and under `auto` a short
    Telugu "yes" has come back as Marathi. None for an agent whose language is told."""

    def __init__(
        self, ledger: CallLedger, *, again: tuple[list[str], str] | None = None, **kwargs: Any
    ) -> None:
        super().__init__(**kwargs)
        self._ledger = ledger
        self._again = again
        #: The sound of the turn being said, and of the last one over, whose words are on their way.
        self._turn = bytearray()
        self._ended = b""

    async def _handle_speech_start(self, message: dict[str, Any]) -> None:
        del self._turn[:-_BEFORE_SPEECH_BYTES]
        await super()._handle_speech_start(message)

    async def _handle_speech_end(self, message: dict[str, Any]) -> None:
        self._ended = bytes(self._turn)
        await super()._handle_speech_end(message)

    async def _handle_final_transcript(self, message: dict[str, Any]) -> None:
        if self._again is not None and (message.get("text") or "").strip():
            message = await self._in_a_language_of_ours(message, *self._again)
        await super()._handle_final_transcript(message)

    async def _in_a_language_of_ours(
        self, message: dict[str, Any], spoken: list[str], address: str
    ) -> dict[str, Any]:
        found = str(message.get("language") or "")
        # A caller in any of these languages says whole answers in English.
        known = {tag.split("-")[0].lower() for tag in (*spoken, "en-IN")}
        if not found or found == "auto" or found.split("-")[0].lower() in known:
            return message
        sound, self._ended = self._ended, b""
        if not sound or len(sound) > _HEARD_AGAIN_BYTES:
            return message
        # What the agent is speaking now, and its own when that is English: a short answer in an
        # Indian language is the one taken for another, and English words are heard in any.
        language = self._ledger.language
        if not language or language.startswith("en-"):
            language = spoken[0]
        told = logger.bind(found=found, language=language)
        try:
            text = await self._hear_again(sound, language, address)
        except (httpx.HTTPError, TimeoutError, ValueError) as exc:
            told.bind(error=type(exc).__name__).warning("not_heard_again")
            return message
        told.bind(words=len(text.split())).info("heard_again")
        return {**message, "text": text, "language": language} if text else message

    async def _hear_again(self, sound: bytes, language: str, address: str) -> str:
        """`sound` through Sarvam's plain request, told its language
        (docs.sarvam.ai/api-reference/speech-to-text/transcribe, 19 Dec 2026). It costs what the
        stream costs for the same seconds (their pricing page, the same day)."""
        held: Any = self._settings
        file = io.BytesIO()
        with wave.open(file, "wb") as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(SAMPLE_RATE)
            out.writeframes(sound)
        async with (
            asyncio.timeout(_HEARD_AGAIN_S),
            httpx.AsyncClient(timeout=_HEARD_AGAIN_S, verify=_tls()) as http,
        ):
            answered = await http.post(
                address,
                headers={"api-subscription-key": self._api_key},
                data={
                    "model": held.model,
                    "mode": held.mode,
                    "language_code": _sarvam_language(language),
                },
                files={"file": ("turn.wav", file.getvalue(), "audio/wav")},
            )
        answered.raise_for_status()
        self._ledger.spend.heard_seconds += len(sound) / BYTES_PER_SECOND
        heard = answered.json()
        return str(heard.get("transcript") or "").strip() if isinstance(heard, dict) else ""

    async def run_stt(self, audio: bytes) -> AsyncGenerator[Frame | None, None]:
        """Keeps what is said during an outage. Pipecat drops it, so a caller who answered in
        the half second a socket took to reopen was not heard."""
        if audio and not self._is_websocket_open():
            self._audio_buffer.extend(audio)
            if len(self._audio_buffer) > _OUTAGE_AUDIO_BYTES:
                del self._audio_buffer[:-_OUTAGE_AUDIO_BYTES]
            yield None
            return
        async for frame in super().run_stt(audio):
            yield frame

    async def _send_audio_chunk(self, chunk: bytes) -> None:
        # Pipecat sends nothing, and says nothing, to a socket that closed since `run_stt` looked;
        # nothing awaits between this and its own look, so the two agree.
        sent = self._is_websocket_open()
        await super()._send_audio_chunk(chunk)
        if self._again is not None:
            self._turn += chunk
            if not self._provider_speech_active:
                del self._turn[:-_BEFORE_SPEECH_BYTES]
            elif len(self._turn) > _HEARD_AGAIN_BYTES:
                # Over the limit is all that has to be known of it.
                del self._turn[: -_HEARD_AGAIN_BYTES - 2]
        if sent:
            self._ledger.spend.heard_seconds += len(chunk) / BYTES_PER_SECOND


def build_hearing(
    cfg: WorkerSettings,
    hearing: HearingConfig,
    key: str,
    ledger: CallLedger,
    spoken: list[str] | None = None,
) -> Hearing:
    """`spoken`: the languages the agent speaks, its own first."""
    return Hearing(
        ledger,
        again=(spoken, cfg.hearing_http_url) if spoken and hearing.language is None else None,
        api_key=key,
        base_url=cfg.hearing_url,
        endpointing="vad",
        sample_rate=SAMPLE_RATE,
        keyterms=hearing.keyterms or None,
        settings=Hearing.Settings(
            model=hearing.model,
            language=hearing.language,
            mode="transcribe",
            stream_type="fast",
            silence_duration_ms=hearing.silence_ms,
            threshold=hearing.threshold,
            min_speech_duration_ms=hearing.min_speech_ms,
        ),
        **_SOCKET,
    )


# -- thinking -------------------------------------------------------------------------------


@cache
def _gemini(key: str, address: str) -> genai.Client:
    """One client for a key, kept for the life of the process: building one reads the
    certificate store twice and blocks every call while it does, and a new one per call pays
    Google's handshake on that call's first answer."""
    connector = aiohttp.TCPConnector(limit=0, keepalive_timeout=120)
    return genai.Client(
        api_key=key,
        http_options=HttpOptions(
            api_version=GEMINI_API_VERSION,
            base_url=address or None,
            aiohttp_client=aiohttp.ClientSession(connector=connector, read_bufsize=1 << 20),
        ),
    )


def told(text: str) -> Any:
    """A message to the model that is nobody's words on the call."""
    return {"role": "developer", "content": text}


class Thinking(GoogleLLMService):
    adapter_class = GeminiTurns

    def __init__(self, ledger: CallLedger, *, address: str, plan: Plan, **kwargs: Any) -> None:
        self._address = address
        super().__init__(**kwargs)
        self._ledger = ledger
        self._plan = plan
        #: The model the answer in hand came from.
        self._answered_by = plan.model
        #: When the model was last asked to speak.
        self.asked_at = float("-inf")
        self._asking: Asking | None = None

    @property
    def asked_twice(self) -> bool:
        """The last answer took a second request, whatever came of it."""
        return self._asking is not None and self._asking.asked_second

    def create_client(self) -> None:
        self._client = _gemini(self._api_key, self._address)

    async def _close_client(self) -> None:
        """The client outlives the call."""

    async def push_frame(
        self, frame: Frame, direction: FrameDirection = FrameDirection.DOWNSTREAM
    ) -> None:
        if isinstance(frame, LLMTextFrame) and frame.text.strip():
            # Here and not further on, because an answer asked for early waits in this service
            # until its turn is over.
            self._ledger.first_token()
        await super().push_frame(frame, direction)

    async def start_llm_usage_metrics(self, tokens: LLMTokenUsage) -> None:
        """Called at the end of every request, an interrupted one too, with what Google had
        counted by then."""
        cached = tokens.cache_read_input_tokens or 0
        if self._answered_by != self._plan.model:
            # Another price, so counted apart, here and in what is checked against it
            # (`gauges.Gauges`).
            self._spent_on_the_second(tokens.prompt_tokens, cached, tokens.completion_tokens)
            return
        self._spent(tokens.prompt_tokens, cached, tokens.completion_tokens)
        await super().start_llm_usage_metrics(tokens)

    def _spent_on_the_second(self, asked: int, cached: int, answered: int) -> None:
        spend = self._ledger.spend
        spend.second_model_input_tokens += asked
        spend.second_model_cached_tokens += cached
        spend.second_model_output_tokens += answered

    def _spent(self, asked: int, cached: int, answered: int, *, side: bool = False) -> None:
        """`side`: asked outside Pipecat's request, so its usage metrics never saw it."""
        ledger = self._ledger
        for spend in (ledger.spend, ledger.side_spend) if side else (ledger.spend,):
            spend.input_tokens += asked
            spend.cached_input_tokens += cached
            spend.output_tokens += answered

    async def _stream_response(self, context: LLMContext) -> AsyncGenerator[Any, None]:
        """Pipecat's, which asks again once and only after giving the first up, with ours
        (`gemini_turns`)."""
        self.asked_at = time.monotonic()
        self._answered_by = self._plan.model
        asking = self._asking = Asking(lambda model: self.ask(context, model), self._plan)
        try:
            async for chunk in asking.answer():
                if asking.speaks is not None:
                    self._answered_by = asking.speaks.model
                yield chunk
        finally:
            self._count_given_up(asking)

    async def ask(self, context: LLMContext, model: str) -> Any:
        """Pipecat's `_stream_content`, of whichever of the two models."""
        held: Any = self._settings
        wanted = await self.get_llm_adapter().get_llm_invocation_params(
            context,
            system_instruction=held.system_instruction,
            ensure_last_message_is_user=not model.startswith(self._PREFILL_SUPPORTED_PATTERNS),
        )
        config = self._build_generation_params(
            system_instruction=wanted["system_instruction"], tools=wanted["tools"] or None
        )
        if model != held.model:
            config.pop("thinking_config", None)
            if (least := _thinking_default(model)[0]) is not None:
                config["thinking_config"] = least
        contents: Any = wanted["messages"]
        return await self._client.aio.models.generate_content_stream(
            model=model, contents=contents, config=GenerateContentConfig(**config)
        )

    def _count_given_up(self, asking: Asking) -> None:
        """A request given up for a quicker one costs what Google had counted of it: one dropped
        before its first piece is not billed, nor one that failed, and one dropped later may be
        (aistudio.google.com/docs/billing, "Am I charged for failed, blocked, or canceled
        requests?", read 19 Dec 2026)."""
        if asking.asked_second:
            self._ledger.asked_beside(won=asking.second_speaks)
        for left in asking.given_up:
            if left.usage is None or left.failed:
                continue
            asked = left.usage.prompt_token_count or 0
            cached = left.usage.cached_content_token_count or 0
            written = (left.usage.candidates_token_count or 0) + (
                left.usage.thoughts_token_count or 0
            )
            if left.model == self._plan.model:
                self._spent(asked, cached, written, side=True)
            else:
                self._spent_on_the_second(asked, cached, written)

    async def caller_finished(self, agent: str, caller: str) -> bool:
        """Whether what the caller has said so far is a whole turn."""
        answer = await self.answer_once(
            f"Agent: {agent[-_FINISHED_CHARS:]}\nCaller: {caller[-_FINISHED_CHARS:]}",
            instruction=_FINISHED_QUESTION,
            # Room for a model that cannot be told not to think.
            max_tokens=64,
        )
        return "MORE" not in answer.upper()

    async def answer_once(
        self,
        contents: str,
        *,
        instruction: str,
        max_tokens: int,
        schema: dict[str, Any] | None = None,
    ) -> str:
        """One answer outside the conversation, asked of the agent's own model so that it is
        charged and counted as the call's other words are. Pipecat's `run_inference` counts
        nothing (`pipecat/classifiers/llm/classifier.py:123`, "The call reports no token
        usage"). `schema` asks for JSON of that shape."""
        held: Any = self._settings
        wanted: dict[str, Any] = {
            "system_instruction": instruction,
            "temperature": 0.0,
            "max_output_tokens": max_tokens,
        }
        if schema is not None:
            wanted["response_mime_type"] = "application/json"
            wanted["response_json_schema"] = schema
        self._maybe_apply_thinking_default(wanted)
        answered = await self._client.aio.models.generate_content(
            model=held.model, contents=contents, config=GenerateContentConfig(**wanted)
        )
        usage = answered.usage_metadata
        if usage is not None:
            self._spent(
                usage.prompt_token_count or 0,
                usage.cached_content_token_count or 0,
                (usage.candidates_token_count or 0) + (usage.thoughts_token_count or 0),
                side=True,
            )
        return answered.text or ""

    async def answer_again(self, context: LLMContext, note: str) -> AsyncIterator[str]:
        """Another answer to the conversation as it stands, in pieces, beside the one being read:
        the same request with `note` at its end, so what Google has cached of it still serves. The
        tools are declared for that reason and may not be called: nothing here runs them."""
        held: Any = self._settings
        asked = LLMContext([*context.messages, told(note)], context.tools, context.tool_choice)
        wanted = await self.get_llm_adapter().get_llm_invocation_params(
            asked,
            system_instruction=held.system_instruction,
            ensure_last_message_is_user=self._should_inject_trailing_user_message(),
        )
        never = {"function_calling_config": {"mode": "NONE"}}
        config = self._build_generation_params(
            system_instruction=wanted["system_instruction"],
            tools=wanted["tools"] or None,
            tool_config=never if wanted["tools"] else None,
        )
        contents: Any = wanted["messages"]
        usage: Any = None
        try:
            async for chunk in await self._client.aio.models.generate_content_stream(
                model=held.model, contents=contents, config=GenerateContentConfig(**config)
            ):
                usage = chunk.usage_metadata or usage
                for candidate in chunk.candidates or ():
                    for part in (candidate.content.parts if candidate.content else None) or ():
                        if part.text and not part.thought:
                            yield part.text
        finally:
            if usage is not None:
                self._spent(
                    usage.prompt_token_count or 0,
                    usage.cached_content_token_count or 0,
                    (usage.candidates_token_count or 0) + (usage.thoughts_token_count or 0),
                    side=True,
                )

    def held_prompt(self) -> str:
        """The instructions the model is given, read from the service that sends them."""
        held: Any = self._settings
        return str(held.system_instruction or "")


def build_thinking(cfg: WorkerSettings, session: VoiceSession, ledger: CallLedger) -> Thinking:
    return Thinking(
        ledger,
        address=cfg.thinking_url,
        api_key=session.keys.google.get_secret_value(),
        # `thinking` is left out: Pipecat then sends the least the model allows, which is none
        # on 2.5 Flash and a level on the models that cannot switch it off.
        settings=Thinking.Settings(
            model=session.thinking.model,
            temperature=session.thinking.temperature,
            max_tokens=session.thinking.max_tokens,
            system_instruction=session.system_prompt,
        ),
        plan=Plan(
            model=session.thinking.model,
            second_model=session.thinking.second_model,
            second_after_s=session.thinking.second_after_ms / 1000,
            share_pct=session.thinking.second_share_pct,
            first_words_s=FIRST_WORDS_S,
            last_chance_s=NEXT_WORDS_S,
            next_words_s=NEXT_WORDS_S,
        ),
    )


# -- speaking -------------------------------------------------------------------------------


@dataclass
class Sentence(AggregatedTextFrame):
    """A sentence of the model's, with where its reply belongs in the conversation."""

    anchor: int = 0


@dataclass
class Line(TTSSpeakFrame):
    """Words the loop says itself: the opening, a nudge, a filler."""

    kind: Kind = "line"
    anchor: int | None = None


def _without_lead_in(sound: bytes, keep: int | None = None) -> bytes:
    """`sound` from just before its first sample that can be heard; empty when none can. `keep`
    is how much of the silence in front of it stays, when not the ordinary moment."""
    if len(sound) % 2:
        return sound
    samples = np.frombuffer(sound, dtype=np.int16)
    # Wider than the samples, whose lowest has no positive.
    heard = np.flatnonzero(np.abs(samples.astype(np.int32)) >= _SILENT_BELOW)
    return (
        sound[max(0, int(heard[0]) * 2 - (_KEPT_BYTES if keep is None else keep)) :]
        if heard.size
        else b""
    )


class _Accounted(TTSService):
    """Tells the ledger what went to the voice and what came back."""

    _ledger: CallLedger
    #: The agent's own language, and the ones it changes to when a caller does.
    _languages: tuple[str, list[str]]
    _reply_language: ReplyLanguage | None = None
    #: The language each piece of speech is spoken in: a voice is told once, before its first word.
    _spoken_in: dict[str, str]
    #: Speech whose first sound has been heard from the voice.
    _sounding: set[str]
    _line: Line | None = None
    _anchor: int = 0
    #: Speaks for a failed voice of the agent's own (`stand_in_behind`).
    _stand_in: bool = False
    _websocket: Any
    _receive_task: Any
    _reconnect_in_progress: bool

    async def _connected_once(self) -> None:
        """A voice that opens its socket as the call begins waits for it here (`_OwnSocket`)."""

    async def _socket_settled(self) -> None:
        """Until a socket being reopened is open. Pipecat's own answer to a closed one is to
        open another from here, and the two then each close the other's."""
        await self._connected_once()
        for _ in range(int(_REOPEN_WAIT_S / 0.05)):
            socket = self._websocket
            if socket is not None and socket.state is State.OPEN:
                if not self._reconnect_in_progress:
                    return
            elif self._receive_task is None or self._receive_task.done():
                return
            await asyncio.sleep(0.05)

    async def _handle_tts_speak(self, frame: TTSSpeakFrame) -> None:
        self._line = frame if isinstance(frame, Line) else None
        try:
            await super()._handle_tts_speak(frame)
        finally:
            self._line = None

    async def _handle_aggregated_text(
        self, src_frame: AggregatedTextFrame, context_id: str | None = None
    ) -> None:
        if isinstance(src_frame, Sentence):
            self._anchor = src_frame.anchor
        await super()._handle_aggregated_text(src_frame, context_id)

    def _language_for(self, text: str, context_id: str) -> str:
        """Pinned with the first sentence: a reply is in one language, and neither provider takes
        a change in the middle of one."""
        if self._line is not None:
            # A line the business or the platform wrote is in the language of its letters.
            self._spoken_in.setdefault(context_id, language_of(text, *self._languages))
        else:
            if self._reply_language is None:
                self._reply_language = ReplyLanguage(*self._languages)
            if context_id in self._spoken_in:
                self._reply_language.goes_on(text)
            else:
                self._spoken_in[context_id] = self._reply_language.begins(
                    text, caller=self._ledger.last_heard()
                )
        self._ledger.language = self._spoken_in[context_id]
        return self._spoken_in[context_id]

    def _account(self, text: str, context_id: str, *, charged: bool = True) -> None:
        line = self._line
        if line is None:
            self._ledger.sent(
                context_id,
                text,
                kind="reply",
                anchor=self._anchor,
                interruptible=True,
                stand_in=self._stand_in,
                charged=charged,
            )
            return
        anchor = line.anchor if line.anchor is not None else self._ledger.anchor()
        self._ledger.sent(
            context_id,
            text,
            kind=line.kind,
            anchor=anchor,
            interruptible=line.interruptible,
            stand_in=self._stand_in,
            charged=charged,
        )

    async def append_to_audio_context(self, context_id: str | None, frame: Any) -> None:
        if isinstance(frame, TTSAudioRawFrame):
            if context_id and context_id not in self._sounding:
                frame.audio = _without_lead_in(frame.audio)
                if not frame.audio:
                    return
                self._sounding.add(context_id)
            self._ledger.received(context_id, len(frame.audio))
        elif isinstance(frame, TTSStoppedFrame):
            self._ledger.synthesis_done(context_id)
        await super().append_to_audio_context(context_id, frame)

    async def on_audio_context_completed(self, context_id: str) -> None:
        self._ledger.synthesis_done(context_id)
        await super().on_audio_context_completed(context_id)


def sarvam_config(language: str, *, speaker: str, pace: float = 1.0) -> dict[str, Any]:
    """What a Sarvam speech socket is told before its first text
    (`sarvam/text-to-speech_web-socket.md`, "config")."""
    return {
        "language_code": _sarvam_language(language),
        "speaker": speaker,
        "speech_sample_rate": str(SAMPLE_RATE),
        "output_audio_codec": "linear16",
        "enable_preprocessing": True,
        "min_buffer_size": _SARVAM_MIN_BUFFER,
        "max_chunk_length": _SARVAM_MAX_CHUNK,
        "pace": pace,
    }


class SarvamVoice(_OwnSocket, _Accounted, SarvamTTSService):  # type: ignore[misc]
    def __init__(
        self,
        ledger: CallLedger,
        *,
        languages: tuple[str, list[str]],
        stand_in: bool = False,
        **kwargs: Any,
    ) -> None:
        if stand_in:
            kwargs["name"] = STAND_IN_VOICE
        super().__init__(**kwargs)
        self._ledger = ledger
        self._stand_in = stand_in
        self._languages, self._spoken_in, self._sounding = languages, {}, set()
        self._told_language = languages[0]
        self._reopening: asyncio.Task[None] | None = None

    async def _send_config(self) -> None:
        """Sarvam's documented `config` fields (`sarvam/text-to-speech_web-socket.md`).
        Pipecat 1.18 sends the language under its SDK's name for it (`target_language_code`) and
        the service's one language, where a reply here is spoken in the caller's."""
        if not self._websocket:
            raise ConnectionError("no voice socket")
        held: Any = self._settings
        data = sarvam_config(self._told_language, speaker=held.voice, pace=held.pace)
        data["min_buffer_size"] = held.min_buffer_size
        data["max_chunk_length"] = held.max_chunk_length
        if isinstance(held.loudness, int | float):
            data["loudness"] = held.loudness
        if held.dict_id:
            data["dict_id"] = held.dict_id
        await self._websocket.send(json.dumps({"type": "config", "data": data}))

    async def run_tts(self, text: str, context_id: str) -> AsyncGenerator[Frame | None, None]:
        if self._reopening is not None:
            with suppress(asyncio.CancelledError):
                await asyncio.wait({self._reopening})
        await self._socket_settled()
        language = self._language_for(text, context_id)
        if language != self._told_language:
            # "You can send a new config later in the session" (`text-to-speech_web-socket.md`).
            self._told_language = language
            if self._websocket is not None and self._websocket.state is State.OPEN:
                await self._send_config()
        self._account(text, context_id)
        async for frame in super().run_tts(text, context_id):
            yield frame

    async def _handle_interruption(
        self, frame: InterruptionFrame, direction: FrameDirection
    ) -> None:
        """Drop the socket and reopen it behind the interruption, not before it.

        Bulbul cannot be told to stop one utterance, so its socket has to go. Pipecat closes
        and reopens it before passing the interruption on, and the caller hears the agent for
        that long after cutting in."""
        mid_speech = self._bot_speaking or self._tts_started
        open_now = [
            self._tts_contexts[c] for c in self.get_audio_contexts() if c in self._tts_contexts
        ]
        only_uninterruptible = bool(open_now) and all(not c.interruptible for c in open_now)
        self._bot_speaking = False
        self._tts_started = False
        await TTSService._handle_interruption(self, frame, direction)
        if not mid_speech or only_uninterruptible:
            return
        self._disconnecting = True
        await self._stop_reopening()
        if self._receive_task:
            await self.cancel_task(self._receive_task)
            self._receive_task = None
        await self._cancel_keepalive_task()
        # Clearing it aborts the connection, with no closing handshake to wait for: Pipecat's
        # `_websocket` setter does that to an open client connection it lets go of
        # (`pipecat/services/websocket_service.py:252-262` in 1.18.0). The close is what tells
        # Sarvam to stop making the speech (`sarvam/text-to-speech_web-socket.md`, "Voice agent
        # barge-in").
        self._websocket = None
        self._reopening = self.create_task(self._connect(), "reopen")

    async def _stop_reopening(self) -> None:
        task, self._reopening = self._reopening, None
        if task is not None and not task.done():
            await self.cancel_task(task)

    async def _disconnect(self) -> None:
        await self._stop_reopening()
        await super()._disconnect()


class CartesiaVoice(_OwnSocket, _Accounted, CartesiaTTSService):  # type: ignore[misc]
    def __init__(
        self, ledger: CallLedger, *, languages: tuple[str, list[str]], **kwargs: Any
    ) -> None:
        super().__init__(**kwargs)
        self._ledger = ledger
        self._languages, self._spoken_in, self._sounding = languages, {}, set()

    def _build_msg(
        self,
        text: str = "",
        continue_transcript: bool = True,
        add_timestamps: bool = True,
        context_id: str = "",
    ) -> str:
        """In the language of this piece of speech. Pipecat's is the service's, and changing that
        would change it for whatever is still being said."""
        whole = json.loads(
            super()._build_msg(text, continue_transcript, add_timestamps, context_id)
        )
        language = self._spoken_in.get(context_id, self._languages[0])
        whole["language"] = language
        base = language.split("-")[0].lower()
        if base not in ("en", self._languages[0].split("-")[0].lower()):
            # Whose way figures are read was said of the agent's own language.
            whole.pop("normalization", None)
        if base != "en":
            # "Emotion tags are supported only for English"
            # (docs.cartesia.ai volume-speed-emotion, 19 Dec 2026).
            (whole.get("generation_config") or {}).pop("emotion", None)
            if not whole.get("generation_config"):
                whole.pop("generation_config", None)
        return json.dumps(whole)

    async def run_tts(self, text: str, context_id: str) -> AsyncGenerator[Frame | None, None]:
        await self._socket_settled()
        self._language_for(text, context_id)
        self._account(text, context_id)
        async for frame in super().run_tts(text, context_id):
            yield frame


#: `gnani.GnaniVoice` is the third. It is built on `_Accounted` here, so this module names it only
#: where it makes one.
Voice = SarvamVoice | CartesiaVoice | _Accounted


def _within(value: float | None, bounds: tuple[float, float]) -> float | None:
    return None if value is None else min(max(value, bounds[0]), bounds[1])


def build_voice(cfg: WorkerSettings, session: VoiceSession, ledger: CallLedger) -> Voice:
    speaking = session.speaking
    if speaking.provider == "gnani":
        return _build_gnani(cfg, session, ledger)
    common: dict[str, Any] = {
        "sample_rate": SAMPLE_RATE,
        "stop_frame_timeout_s": _VOICE_QUIET_S,
        # Both voices join the pieces they are sent exactly as they came, and "six.Anything"
        # is one word to them.
        "append_trailing_space": True,
        "languages": (speaking.language, speaking.other_languages),
        **_SOCKET,
    }
    if speaking.provider == "cartesia":
        if session.keys.cartesia is None:
            raise ValueError("a Cartesia voice needs a Cartesia key")
        return CartesiaVoice(
            ledger,
            api_key=session.keys.cartesia.get_secret_value(),
            url=cfg.cartesia_speech_url,
            settings=CartesiaVoice.Settings(
                model=speaking.model,
                voice=speaking.voice,
                language=speaking.language,
                generation_config=GenerationConfig(
                    speed=_within(speaking.speed, _CARTESIA_SPEED),
                    volume=_within(speaking.volume, _CARTESIA_VOLUME),
                    emotion=speaking.emotion,
                ),
                pronunciation_dict_id=speaking.dictionary_id,
                normalization=speaking.read_numbers_as,
            ),
            **common,
        )
    return SarvamVoice(
        ledger,
        api_key=session.keys.sarvam.get_secret_value(),
        url=cfg.sarvam_speech_url,
        settings=SarvamVoice.Settings(
            model=speaking.model,
            voice=speaking.voice,
            language=speaking.language,
            pace=_within(speaking.speed, _SARVAM_SPEED) or 1.0,
            loudness=_within(speaking.volume, _SARVAM_VOLUME),
            min_buffer_size=_SARVAM_MIN_BUFFER,
            dict_id=speaking.dictionary_id,
        ),
        **common,
    )


def _stand_in(session: VoiceSession) -> tuple[str, str]:
    """(model, speaker) of the voice that takes over: the one our API chose for this agent, which
    is of the same gender, or the one in this image."""
    chosen = session.speaking.stand_in
    return (chosen.model, chosen.voice) if chosen is not None else stand_in_voice()


def gnani_link(cfg: WorkerSettings, session: VoiceSession) -> GnaniLink:
    speaking = session.speaking
    if session.keys.gnani is None:
        raise ValueError("a Gnani voice needs a Gnani key")
    return GnaniLink(
        cfg.gnani_speech_url,
        session.keys.gnani.get_secret_value(),
        _tls(),
        model=speaking.model,
        voice=speaking.voice,
        speed=speaking.speed,
        sample_rate=SAMPLE_RATE,
    )


def stand_in_link(cfg: WorkerSettings, session: VoiceSession) -> SarvamLink:
    model, speaker = _stand_in(session)
    return SarvamLink(
        cfg.sarvam_speech_url,
        session.keys.sarvam.get_secret_value(),
        _tls(),
        model=model,
        speaker=speaker,
        config=lambda language: sarvam_config(language, speaker=speaker),
        language=session.speaking.language,
    )


def _build_gnani(cfg: WorkerSettings, session: VoiceSession, ledger: CallLedger) -> Voice:
    # Built on `_Accounted` here, so it cannot be imported before this module is whole.
    from voice_worker.gnani import GnaniVoice

    speaking = session.speaking
    return GnaniVoice(
        ledger,
        own=gnani_link(cfg, session),
        stand_in=stand_in_link(cfg, session) if session.loop.voice_failover else None,
        first_sound_s=session.loop.first_sound_ms / 1000,
        languages=(speaking.language, speaking.other_languages),
        sample_rate=SAMPLE_RATE,
        stop_frame_timeout_s=_VOICE_QUIET_S,
    )


def stand_in_behind(
    cfg: WorkerSettings, session: VoiceSession, ledger: CallLedger, voice: Voice
) -> ServiceSwitcher[ServiceSwitcherStrategyFailover] | None:
    """`voice` with a Sarvam stand-in behind it, which Pipecat's failover speaks through once
    `voice` can no longer work (`is_usable`, `pipecat/pipeline/service_switcher.py:180-245`).
    None for a Sarvam voice: its stand-in would be the same provider on the same key, which fails
    with it, so the call still ends on the last line said over plain HTTP (`last_words`). None for
    a Gnani voice, which holds its stand-in itself (`gnani.GnaniVoice`).

    The stand-in is the voice a last line is said in when the agent's cannot speak, and it is the
    only second provider the loop holds a key for: the hearing and the model have none."""
    if not isinstance(voice, CartesiaVoice) or not session.loop.voice_failover:
        return None
    speaking = session.speaking
    model, speaker = _stand_in(session)
    stand_in = SarvamVoice(
        ledger,
        api_key=session.keys.sarvam.get_secret_value(),
        url=cfg.sarvam_speech_url,
        settings=SarvamVoice.Settings(
            model=model,
            voice=speaker,
            language=speaking.language,
            pace=1.0,
            min_buffer_size=_SARVAM_MIN_BUFFER,
        ),
        sample_rate=SAMPLE_RATE,
        stop_frame_timeout_s=_VOICE_QUIET_S,
        append_trailing_space=True,
        languages=(speaking.language, speaking.other_languages),
        stand_in=True,
        **_SOCKET,
    )
    return ServiceSwitcher([voice, stand_in], ServiceSwitcherStrategyFailover)


# -- last words -------------------------------------------------------------------------------


def _sarvam_language(tag: str) -> str:
    """Sarvam's speech endpoints call Odia `od` (`text-to-speech_web-socket.md`, "config")."""
    return "od-IN" if tag.split("-")[0].lower() == "or" else tag


async def _cartesia_bytes(
    http: httpx.AsyncClient,
    cfg: WorkerSettings,
    key: str,
    speaking: SpeakingConfig,
    language: str,
    text: str,
) -> bytes:
    answered = await http.post(
        cfg.cartesia_speech_http_url,
        headers={"X-API-Key": key, "Cartesia-Version": _CARTESIA_VERSION},
        json={
            "model_id": speaking.model,
            "transcript": text,
            "voice": {"mode": "id", "id": speaking.voice},
            "language": language,
            **({"normalization": speaking.read_numbers_as} if speaking.read_numbers_as else {}),
            "output_format": {
                "container": "raw",
                "encoding": "pcm_s16le",
                "sample_rate": SAMPLE_RATE,
            },
        },
    )
    answered.raise_for_status()
    return answered.content


async def _gnani_bytes(
    http: httpx.AsyncClient,
    cfg: WorkerSettings,
    key: str,
    speaking: SpeakingConfig,
    language: str,
    text: str,
) -> bytes:
    answered = await http.post(
        cfg.gnani_speech_http_url,
        headers={"X-API-Key-ID": key},
        json=gnani_speech.request(
            gnani_speech.readable(text),
            voice=speaking.voice,
            model=speaking.model,
            language=language,
            speed=speaking.speed,
            audio=gnani_speech.phone_audio(SAMPLE_RATE),
        ),
    )
    answered.raise_for_status()
    return answered.content


async def _sarvam_bytes(
    http: httpx.AsyncClient,
    cfg: WorkerSettings,
    key: str,
    *,
    model: str,
    speaker: str,
    language: str,
    text: str,
) -> bytes:
    answered = await http.post(
        cfg.sarvam_speech_http_url,
        headers={"api-subscription-key": key},
        json={
            "text": text,
            "language_code": _sarvam_language(language),
            "speaker": speaker,
            "model": model,
            "speech_sample_rate": SAMPLE_RATE,
            "output_audio_codec": "linear16",
        },
    )
    answered.raise_for_status()
    return base64.b64decode(answered.json()["audios"][0])


async def in_own_voice(
    cfg: WorkerSettings, session: VoiceSession, text: str, language: str, *, timeout_s: float
) -> bytes:
    """`text` in the agent's own voice over plain HTTP at the call's rate, with no stand-in:
    how the delay measure makes its caller's lines. Raises what the provider's answer raises."""
    speaking, keys = session.speaking, session.keys
    async with httpx.AsyncClient(timeout=timeout_s, verify=_tls()) as http:
        if speaking.provider == "cartesia" and keys.cartesia is not None:
            return await _cartesia_bytes(
                http, cfg, keys.cartesia.get_secret_value(), speaking, language, text
            )
        if speaking.provider == "gnani" and keys.gnani is not None:
            return await _gnani_bytes(
                http, cfg, keys.gnani.get_secret_value(), speaking, language, text
            )
        return await _sarvam_bytes(
            http,
            cfg,
            keys.sarvam.get_secret_value(),
            model=speaking.model,
            speaker=speaking.voice,
            language=language,
            text=text,
        )


@dataclass(frozen=True, slots=True)
class LastWords:
    """A last line as sound, and whether Sarvam said it for a voice of another provider: those
    characters are the stand-in's, at its own price (`ledger.CallLedger.sent`)."""

    sound: bytes
    stand_in: bool


async def last_words(cfg: WorkerSettings, session: VoiceSession, text: str) -> LastWords | None:
    """`text` as sound, over plain HTTP, for a call whose voice socket has failed: in the
    agent's own voice if its provider still answers, else in a stand-in from Sarvam. None when
    neither does, and the line then closes without a word."""
    speaking, keys = session.speaking, session.keys
    # The caller may have changed the language since the call began.
    language = language_of(text, speaking.language, speaking.other_languages)
    async with httpx.AsyncClient(timeout=LAST_WORDS_TIMEOUT_S / 2, verify=_tls()) as http:

        async def own() -> LastWords:
            if speaking.provider == "cartesia" and keys.cartesia is not None:
                key = keys.cartesia.get_secret_value()
                sound = await _cartesia_bytes(http, cfg, key, speaking, language, text)
            elif speaking.provider == "gnani" and keys.gnani is not None:
                key = keys.gnani.get_secret_value()
                sound = await _gnani_bytes(http, cfg, key, speaking, language, text)
            else:
                sound = await by_sarvam(speaking.model, speaking.voice)
            return LastWords(sound, stand_in=False)

        async def stand_in() -> LastWords:
            # Sarvam saying a line for a Sarvam voice is priced in the minute of the agent's own.
            sound = await by_sarvam(*_stand_in(session))
            return LastWords(sound, stand_in=speaking.provider != "sarvam")

        async def by_sarvam(model: str, speaker: str) -> bytes:
            return await _sarvam_bytes(
                http,
                cfg,
                keys.sarvam.get_secret_value(),
                model=model,
                speaker=speaker,
                language=language,
                text=text,
            )

        # A Gnani voice that failed has already moved the call to the stand-in's voice.
        ways = (stand_in, own) if speaking.provider == "gnani" else (own, stand_in)
        for way in ways:
            try:
                return await way()
            except (httpx.HTTPError, KeyError, IndexError, ValueError) as exc:
                logger.bind(error=type(exc).__name__).warning("last_words_failed")
    logger.error("last_words_not_said")
    return None


__all__ = [
    "Hearing",
    "LastWords",
    "Line",
    "Sentence",
    "Thinking",
    "Voice",
    "build_hearing",
    "build_thinking",
    "build_voice",
    "gnani_link",
    "in_own_voice",
    "last_words",
    "stand_in_behind",
    "stand_in_link",
    "told",
    "warm_tls",
]
