"""How long the call loop takes to answer, measured where it runs (`runbooks/voice-worker.md`,
"Measure the delay").

    python -m voice_worker.measure          shows what a run would spend, and spends nothing
    python -m voice_worker.measure --yes    runs it: the table on stderr, the JSON on stdout
    python -m voice_worker.measure --shapes --yes
                                            no call: asks whether Google takes every request a call
                                            can make (`shapes`)
    python -m voice_worker.measure --yes --remote <Pipecat Cloud generic WebSocket address>
                                            the same, run inside a Pipecat Cloud session

A REAL CALL, LESS THE PHONE COMPANY. The loop's own `Call` runs here with the session our API
would give a call to a made-up business (`apps/api/worker/voice_measure.py`): the same keys,
models, settings and composed instructions, the same pipeline, Plivo's framing and the ledger
that times every real call. Only the far end is ours: a phone on this machine streams Plivo's
`media` messages (8 kHz mu-law, 20 ms each, silence between words, as Plivo sends them) into the
loop's socket in real time, and listens to what comes back. What the caller says is the agent's
own voice reading fixed lines (`measure_lines.json`), made once over plain HTTP.

Each turn is reported twice: as the loop's ledger times it (`TurnTiming`, what a real call
stores), and as the phone saw it, from the frame that carried the caller's last audible sound
to the first sound of the agent. The phone runs on a thread and event loop of its own, so its
clock is not held up by the call it is timing.

Nothing is reported to our API and nothing is stored there: no call, no report, no ledger
entry. What it spends is the providers' own: their counts are printed at the end.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import hmac
import json
import os
import platform
import socket
import ssl
import sys
import time
import uuid
from collections.abc import Awaitable, Callable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import cache
from importlib import metadata
from pathlib import Path
from typing import Any, Final, TypeGuard
from urllib.parse import urlencode, urlsplit

import google.genai as genai
import httpx
import numpy as np
import uvicorn
import websockets
from fastapi import FastAPI, WebSocket
from loguru import logger
from pipecat.audio import g711
from pipecat.processors.aggregators.llm_context import LLMContext
from whyb_shared.loop_knock import START_LIMIT_S
from whyb_shared.voice_session import (
    MEASURE_PATH,
    CallReport,
    MeasureRequest,
    TurnTiming,
    VoiceSession,
)

from voice_worker.api_client import ApiClient
from voice_worker.call import Call
from voice_worker.carrier import shake_hands
from voice_worker.latency import Probe, TurnRecord, report, table
from voice_worker.ledger import CallLedger
from voice_worker.logs import set_up_logging
from voice_worker.measure_voices import characters, time_voices, voices_table
from voice_worker.providers import (
    _gemini,
    build_hearing,
    build_thinking,
    build_voice,
    gnani_link,
    in_own_voice,
    stand_in_link,
)
from voice_worker.settings import BYTES_PER_SECOND, SAMPLE_RATE, WorkerSettings, settings
from voice_worker.shapes import check_shapes, requests_made, shapes_report, shapes_table
from voice_worker.voice_links import VoiceLink

#: One frame of the carrier's stream: 20 ms (`plivo/.../audio-streaming-reference.md`, `media`:
#: about 160 bytes of 8 kHz mu-law each).
FRAME_BYTES: Final = BYTES_PER_SECOND // 50
_SILENCE: Final = bytes(FRAME_BYTES)
#: Quieter than this is nothing (-50 dB of full scale), as `providers._SILENT_BELOW` has it.
SILENT_BELOW: Final = 100
#: A caller's line longer than this is cut: it bounds what the hearing is paid for.
MAX_LINE_S: Final = 8.0
#: The most a turn waits for the agent's first sound, and the quiet that ends its answer.
REPLY_LIMIT_S: Final = 25.0
QUIET_S: Final = 1.2
#: The opening, said before the first line, is waited for this long at most.
OPENING_LIMIT_S: Final = 30.0
#: The agent's sound in a message must be this much louder than what came while it was quiet:
#: an office sound under the call is not the agent speaking.
_OVER_BACKGROUND: Final = 4
_HEARD_PEAK: Final = 1000
TURNS_MOST: Final = 30
#: Each connection is timed this many times.
PROBE_TRIES: Final = 5
_PROBE_TIMEOUT_S: Final = 5.0
_MAKE_LINE_TIMEOUT_S: Final = 20.0
_BETWEEN_REQUESTS_S: Final = 1.1
#: Model requests one turn can make: an early answer, the answer, and in `check` mode the question
#: whether the caller had finished.
_REQUESTS_PER_TURN: Final = 3
#: What one turn adds to the conversation the next request carries, beyond the reply ceiling: the
#: caller's words.
_CALLER_TOKENS: Final = 100
_CHECK_TOKENS: Final = 400


class MeasureError(Exception):
    """A run that could not be made, in words for the operator."""


# -- the caller's lines ------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class CallerLine:
    text: str
    language: str


@cache
def _data() -> dict[str, Any]:
    raw: dict[str, Any] = json.loads(
        Path(__file__).with_name("measure_lines.json").read_text(encoding="utf-8")
    )
    return raw


def caller_lines(language: str) -> list[CallerLine]:
    """The agent's own language's lines, then the English ones."""
    by_language: Mapping[str, list[str]] = _data()["lines"]
    order = [language] + (["en-IN"] if language != "en-IN" else [])
    lines = [CallerLine(text, tag) for tag in order for text in by_language.get(tag, ())]
    if not lines:
        raise MeasureError(f"measure_lines.json has no lines for {language} or English")
    return lines


@dataclass(frozen=True, slots=True)
class SpokenLine:
    line: CallerLine
    #: 16-bit samples at the call's rate, from just before the first sound.
    pcm: bytes
    #: Where the last audible sample ends, in bytes.
    last_sound: int

    @property
    def seconds(self) -> float:
        return len(self.pcm) / BYTES_PER_SECOND


def shaped(line: CallerLine, pcm: bytes) -> SpokenLine:
    """`pcm` without its lead-in, cut at `MAX_LINE_S`, with where its last sound ends."""
    samples = np.frombuffer(pcm[: len(pcm) // 2 * 2], dtype=np.int16).astype(np.int32)
    heard = np.flatnonzero(np.abs(samples) >= SILENT_BELOW)
    if not heard.size:
        raise MeasureError("the voice gave back silence for a caller's line")
    start = max(0, int(heard[0]) - SAMPLE_RATE * 30 // 1000) * 2
    cut = pcm[start : start + int(MAX_LINE_S * BYTES_PER_SECOND)]
    kept = heard[heard * 2 < start + len(cut)]
    return SpokenLine(line, cut, int(kept[-1]) * 2 + 2 - start)


async def speak_lines(
    cfg: WorkerSettings, session: VoiceSession, lines: Sequence[CallerLine]
) -> list[SpokenLine]:
    spoken: list[SpokenLine] = []
    for line in lines:
        if spoken and _side_by_side(session):
            # Over HTTP the smaller Gnani plans take one request a second.
            await asyncio.sleep(_BETWEEN_REQUESTS_S)
        pcm = await in_own_voice(
            cfg, session, line.text, line.language, timeout_s=_MAKE_LINE_TIMEOUT_S
        )
        spoken.append(shaped(line, pcm))
    return spoken


# -- our API -------------------------------------------------------------------------------


async def fetch_session(
    cfg: WorkerSettings, request: MeasureRequest, *, http: httpx.AsyncClient | None = None
) -> VoiceSession:
    """The session from our API, with the loop's own secret. Its refusal is said in its words."""
    async with httpx.AsyncClient(timeout=15.0) if http is None else _Kept(http) as client:
        answered = await client.post(
            f"{cfg.worker_api_base_url.rstrip('/')}{MEASURE_PATH}",
            headers={"Authorization": f"Bearer {cfg.worker_api_token.get_secret_value()}"},
            json=request.model_dump(mode="json", exclude_none=True),
        )
    if answered.status_code == 401:
        raise MeasureError(
            "our API refused the loop's secret: WORKER_API_TOKEN is not the console's"
        )
    if answered.status_code >= 400:
        try:
            problem = answered.json()
            said = f"{problem.get('detail', '')} {problem.get('remediation', '')}".strip()
        except ValueError:
            said = ""
        raise MeasureError(f"our API answered {answered.status_code}: {said or 'no reason given'}")
    return VoiceSession.model_validate(answered.json(), extra="ignore")


class _Kept:
    """An injected client, left open for whoever made it."""

    def __init__(self, http: httpx.AsyncClient) -> None:
        self._http = http

    async def __aenter__(self) -> httpx.AsyncClient:
        return self._http

    async def __aexit__(self, *_exc: object) -> None:
        return None


class QuietApi(ApiClient):
    """Our API as the measured call sees it: told nothing, as the measure is nobody's call."""

    async def leaving(self, engine_call_id: str, part: int) -> None:
        return None

    async def cannot_begin(self, engine_call_id: str, part: int) -> None:
        return None

    async def so_far(self, report: CallReport) -> bool:
        return True

    async def report(self, report: CallReport) -> bool:
        return True


# -- what is spent -------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Spend:
    """What a run will spend at the most, from the session and the lines."""

    voice_characters: int
    #: Sent to each of Gnani and its Sarvam stand-in to time them alone; 0 for another voice.
    side_by_side_characters: int
    hearing_seconds_most: float
    prompt_tokens: int | None
    input_tokens_most: int | None
    output_tokens_most: int
    model_requests_most: int


def spend_before(
    session: VoiceSession, lines: Sequence[CallerLine], turns: int, prompt_tokens: int | None
) -> Spend:
    """Upper bounds, each from a limit the run itself keeps: a line is cut at `MAX_LINE_S`, a
    reply waited for `REPLY_LIMIT_S`, and each reply is held to the agent's reply ceiling."""
    ceiling = session.thinking.max_tokens
    check = session.turn_taking.mode == "check"
    asked = 2 * turns + (turns if check else 0)
    input_most = None
    if prompt_tokens is not None:
        input_most = sum(
            2 * (prompt_tokens + k * (ceiling + _CALLER_TOKENS)) for k in range(turns)
        ) + (turns * _CHECK_TOKENS if check else 0)
    return Spend(
        voice_characters=sum(len(line.text) for line in lines),
        side_by_side_characters=characters(lines) if _side_by_side(session) else 0,
        hearing_seconds_most=OPENING_LIMIT_S + turns * (MAX_LINE_S + REPLY_LIMIT_S + QUIET_S),
        prompt_tokens=prompt_tokens,
        input_tokens_most=input_most,
        output_tokens_most=asked * ceiling,
        model_requests_most=asked,
    )


def _side_by_side(session: VoiceSession) -> bool:
    return session.speaking.provider == "gnani"


def spend_text(session: VoiceSession, spend: Spend, turns: int) -> str:
    voice, hearing, thinking = session.speaking, session.hearing, session.thinking
    counted = (
        f"{spend.prompt_tokens:,} tokens, counted just now by Google"
        if spend.prompt_tokens is not None
        else "not counted (Google's count_tokens did not answer)"
    )
    inputs = (
        f"at most {spend.input_tokens_most:,} input tokens"
        if spend.input_tokens_most is not None
        else "input tokens not bounded, as the instructions were not counted"
    )
    return "\n".join(
        [
            f"A run of {turns} turns spends at the most, on our own keys:",
            f"  voice ({voice.provider} {voice.model}, voice {voice.voice}): "
            f"{spend.voice_characters} characters to make the caller's lines once, then the "
            f"agent's opening and {turns} replies of at most {thinking.max_tokens} tokens each",
            *(
                [
                    f"  the voice timed alone: {spend.side_by_side_characters} characters to Gnani "
                    "and as many to the Sarvam voice that stands in for it"
                ]
                if spend.side_by_side_characters
                else []
            ),
            f"  hearing ({hearing.provider} {hearing.model}): at most "
            f"{spend.hearing_seconds_most:,.0f} seconds of audio",
            f"  thinking ({thinking.model}): the instructions are {counted}; "
            f"at most {spend.model_requests_most} requests, {inputs}, "
            f"at most {spend.output_tokens_most:,} output tokens",
            "What it really spent is counted by the loop and printed at the end.",
        ]
    )


async def count_prompt(session: VoiceSession, cfg: WorkerSettings) -> int | None:
    """The instructions' tokens by Google's own count. The Developer API counts text only, so
    the instructions are counted as text (google-genai 3.4.0 refuses `system_instruction` in
    `count_tokens` outside Vertex)."""
    client = _gemini(session.keys.google.get_secret_value(), cfg.thinking_url)
    try:
        counted = await client.aio.models.count_tokens(
            model=session.thinking.model, contents=session.system_prompt
        )
    except Exception as exc:
        logger.bind(error=type(exc).__name__).warning("measure_count_failed")
        return None
    return counted.total_tokens


# -- what the services send ------------------------------------------------------------------


def what_is_sent(cfg: WorkerSettings, session: VoiceSession) -> dict[str, Any]:
    """Each provider's settings as the loop's own builders make them for this session, read from
    the services a call would run, keys left out. A service learns its sample rate when the
    pipeline starts, so the rate shown is the one the builders give it."""
    ledger = CallLedger(LLMContext())
    hearing: Any = build_hearing(cfg, session.hearing, "-", ledger)
    thinking: Any = build_thinking(cfg, session, ledger)
    voice: Any = build_voice(cfg, session, ledger)
    rate = {"sample_rate": SAMPLE_RATE}
    asked = thinking._build_generation_params()
    asked.pop("system_instruction", None)
    sent: dict[str, Any] = {
        "hearing": {"url": cfg.hearing_url, "query": {**hearing._query_params(), **rate}},
        "thinking": {
            "model": session.thinking.model,
            "generation": json.loads(json.dumps(asked, default=str)),
            "instructions_chars": len(session.system_prompt),
        },
    }
    if session.speaking.provider == "cartesia":
        message = json.loads(voice._build_msg("-", context_id="measure"))
        message.pop("transcript", None)
        message["output_format"] = {**message["output_format"], **rate}
        sent["voice"] = {"url": cfg.cartesia_speech_url, "message": message}
    elif session.speaking.provider == "gnani":
        message = gnani_link(cfg, session).message("-", session.speaking.language)
        message.pop("text")
        sent["voice"] = {"url": cfg.gnani_speech_url, "message": message}
    else:
        held = voice._settings
        sent["voice"] = {
            "url": cfg.sarvam_speech_url,
            "config": {
                "model": held.model,
                "speaker": held.voice,
                "language_code": session.speaking.language,
                "speech_sample_rate": SAMPLE_RATE,
                "pace": held.pace,
                "loudness": held.loudness,
                "min_buffer_size": held.min_buffer_size,
            },
        }
    return sent


# -- the network -------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Target:
    name: str
    host: str
    port: int
    tls: bool
    note: str = ""


def _host_of(url: str, default: str = "") -> tuple[str, int]:
    parts = urlsplit(url) if url else None
    if parts is None or not parts.hostname:
        return default, 443
    return parts.hostname, parts.port or 443


def google_address() -> str:
    """Where the model SDK sends a request when the loop names no address: read from the SDK
    itself, so it is the address a call really uses. Building a client opens no connection."""
    client: Any = genai.Client(api_key="unused")
    return str(client._api_client._http_options.base_url)


def targets(cfg: WorkerSettings) -> list[Target]:
    """The providers at the addresses this loop is configured with, and Plivo's Mumbai hosts."""
    found: list[Target] = []
    for name, url in (
        ("sarvam hearing", cfg.hearing_url),
        ("sarvam voice", cfg.sarvam_speech_url),
        ("cartesia voice", cfg.cartesia_speech_url),
        ("gnani voice", cfg.gnani_speech_url),
    ):
        host, port = _host_of(url)
        found.append(Target(name, host, port, True))
    host, port = _host_of(cfg.thinking_url or google_address())
    found.append(Target("google gemini", host, port, True))
    # Sarvam's two share a host, and one connection time is enough for both.
    unique: list[Target] = []
    for target in found:
        if all((t.host, t.port) != (target.host, target.port) for t in unique):
            unique.append(target)
    for entry in _data()["plivo"]:
        unique.append(
            Target(
                str(entry["name"]),
                str(entry["host"]),
                int(entry["port"]),
                bool(entry["tls"]),
                "" if entry["tls"] else "TCP connection only; signalling host, not the media path",
            )
        )
    return unique


def _probe_once(target: Target, probe: Probe) -> None:
    started = time.perf_counter()
    try:
        address = socket.getaddrinfo(target.host, target.port, type=socket.SOCK_STREAM)[0]
        resolved = time.perf_counter()
        with socket.socket(address[0], address[1], address[2]) as raw:
            raw.settimeout(_PROBE_TIMEOUT_S)
            raw.connect(address[4])
            connected = time.perf_counter()
            probe.dns_ms.append(round((resolved - started) * 1000))
            probe.tcp_ms.append(round((connected - resolved) * 1000))
            if target.tls:
                with ssl.create_default_context().wrap_socket(raw, server_hostname=target.host):
                    probe.tls_ms.append(round((time.perf_counter() - connected) * 1000))
    except (OSError, ssl.SSLError) as exc:
        probe.failures.append(type(exc).__name__)


def probe(target: Target, tries: int = PROBE_TRIES) -> Probe:
    """Name lookup, TCP connection and TLS handshake, each timed on its own, `tries` times."""
    found = Probe(target.name, target.host, target.port, target.tls, target.note)
    for _ in range(tries):
        _probe_once(target, found)
    return found


async def probe_all(found: Sequence[Target]) -> list[Probe]:
    return [await asyncio.to_thread(probe, target) for target in found]


# -- the phone -----------------------------------------------------------------------------------


@dataclass(slots=True)
class PhoneTurn:
    #: When the line's first frame, and the frame with its last sound, went to the loop.
    started_at: float
    stopped_at: float | None = None
    first_sound_at: float | None = None


@dataclass(slots=True)
class _Heard:
    at: float
    peak: int


@dataclass(slots=True)
class Phone:
    """Plivo's end of the stream, timed by `time.monotonic`, which every thread shares."""

    url: str
    lines: Sequence[SpokenLine]
    turns: int
    call_id: str = field(default_factory=lambda: f"measure-{uuid.uuid4().hex}")
    log: list[PhoneTurn] = field(default_factory=list)
    heard: list[_Heard] = field(default_factory=list)
    opened: bool = False
    #: Whether the loop has begun to answer a turn taken since a moment. Asked from the phone's
    #: thread: a filler and then a pause is not the end of an answer.
    answered: Callable[[float], bool] = lambda _since: True
    _frames: list[tuple[bytes, bool]] = field(default_factory=list)
    _stopped: asyncio.Event | None = None
    _closed: bool = False

    def _start(self) -> str:
        start = {
            "callId": self.call_id,
            "streamId": f"stream-{self.call_id}",
            "accountId": "measure",
            "tracks": ["inbound"],
            "mediaFormat": {"encoding": "audio/x-mulaw", "sampleRate": SAMPLE_RATE},
        }
        return json.dumps({"event": "start", "sequenceNumber": 1, "start": start})

    def _media(self, pcm: bytes, number: int) -> str:
        # The codec Pipecat's Plivo framing decodes with (`serializers/plivo.py`).
        payload = base64.b64encode(g711.pcm_to_ulaw(pcm)).decode()
        media = {
            "track": "inbound",
            "timestamp": str(number * 20),
            "chunk": number,
            "payload": payload,
        }
        stream = f"stream-{self.call_id}"
        return json.dumps({"event": "media", "streamId": stream, "media": media})

    def queue(self, line: SpokenLine) -> None:
        pcm = line.pcm.ljust(-(-len(line.pcm) // FRAME_BYTES) * FRAME_BYTES, b"\0")
        last = (line.last_sound - 1) // FRAME_BYTES
        self._frames.extend(
            (pcm[at : at + FRAME_BYTES], at // FRAME_BYTES == last)
            for at in range(0, len(pcm), FRAME_BYTES)
        )

    async def _stream(self, socket_: Any) -> None:
        due, number = time.monotonic(), 0
        with suppress(websockets.ConnectionClosed):
            while not self._closed:
                frame, last = self._frames.pop(0) if self._frames else (_SILENCE, False)
                number += 1
                await socket_.send(self._media(frame, number))
                if last and self.log:
                    self.log[-1].stopped_at = time.monotonic()
                    assert self._stopped is not None
                    self._stopped.set()
                due += 0.02
                await asyncio.sleep(max(0.0, due - time.monotonic()))

    async def _listen(self, socket_: Any) -> None:
        with suppress(websockets.ConnectionClosed):
            async for raw in socket_:
                message = json.loads(raw)
                if message.get("event") != "playAudio":
                    continue
                pcm = g711.ulaw_to_pcm(base64.b64decode(message["media"]["payload"]))
                samples = np.frombuffer(pcm[: len(pcm) // 2 * 2], dtype=np.int16)
                peak = int(np.abs(samples.astype(np.int32)).max()) if samples.size else 0
                self.heard.append(_Heard(time.monotonic(), peak))
        self._closed = True

    def _loud(self, since: float) -> float:
        """How loud the agent must be to count as speaking: well over the sound of its quiet."""
        before = [h.peak for h in self.heard if since - 1.0 <= h.at < since]
        return max(_HEARD_PEAK, _OVER_BACKGROUND * max(before, default=0))

    async def _until_spoken(
        self, since: float, limit_s: float, turn_began: float | None = None
    ) -> float | None:
        """When the agent's first sound after `since` arrived, once it has answered the turn that
        began at `turn_began` and fallen quiet; None when it never spoke."""
        loud = self._loud(since)
        until = since + limit_s
        first: float | None = None
        while time.monotonic() < until and not self._closed:
            sounds = [h.at for h in self.heard if h.at > since and h.peak >= loud]
            if sounds:
                first = first or sounds[0]
                quiet = time.monotonic() - sounds[-1] >= QUIET_S
                if quiet and (turn_began is None or self.answered(turn_began)):
                    return first
            await asyncio.sleep(0.02)
        return first

    async def run(self) -> None:
        self._stopped = asyncio.Event()
        async with websockets.connect(self.url, max_size=None) as socket_:
            await socket_.send(self._start())
            tasks = [
                asyncio.create_task(self._stream(socket_)),
                asyncio.create_task(self._listen(socket_)),
            ]
            try:
                self.opened = (
                    await self._until_spoken(time.monotonic(), OPENING_LIMIT_S) is not None
                )
                for number in range(self.turns if self.opened else 0):
                    if self._closed:
                        break
                    self._stopped.clear()
                    self.log.append(PhoneTurn(time.monotonic()))
                    self.queue(self.lines[number % len(self.lines)])
                    await asyncio.wait_for(self._stopped.wait(), MAX_LINE_S + 2)
                    stopped = self.log[-1].stopped_at
                    assert stopped is not None
                    self.log[-1].first_sound_at = await self._until_spoken(
                        stopped, REPLY_LIMIT_S, self.log[-1].started_at
                    )
            finally:
                self._closed = True
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)


def ring_on_a_thread(phone: Phone) -> Awaitable[None]:
    """The phone on a thread and event loop of its own."""

    def go() -> None:
        asyncio.run(phone.run())

    return asyncio.to_thread(go)


# -- the loop ------------------------------------------------------------------------------------


@dataclass(slots=True)
class Answered:
    """The measured call as the loop held it."""

    call: Call | None = None
    #: `time.monotonic()` at the ledger's zero.
    zero: float = 0.0
    done: asyncio.Event = field(default_factory=asyncio.Event)


def answer_since(answered: Answered, since: float) -> bool:
    """A turn whose caller stop is after `since` has begun to sound its answer."""
    call = answered.call
    if call is None:
        return False
    return any(
        t.answer_audio_ms is not None
        and t.caller_stopped_ms is not None
        and answered.zero + t.caller_stopped_ms / 1000 >= since
        for t in list(call.ledger.timings)
    )


def _free_port() -> int:
    with socket.socket() as probe_:
        probe_.bind(("127.0.0.1", 0))
        return int(probe_.getsockname()[1])


async def run_call(
    cfg: WorkerSettings, session: VoiceSession, lines: Sequence[SpokenLine], turns: int
) -> tuple[Phone, Answered]:
    """One call through the loop's own `Call`, on a socket of this machine's loopback."""
    answered = Answered()
    api = QuietApi(cfg)
    app = FastAPI()

    async def take(websocket: WebSocket) -> None:
        await websocket.accept()
        try:
            stream = await shake_hands(websocket)
            call = Call(websocket, stream, session, cfg, api)
            answered.zero = time.monotonic() - call.ledger.now_ms() / 1000
            answered.call = call
            await call.run()
        finally:
            answered.done.set()

    app.add_api_websocket_route("/ws/plivo", take)
    port = _free_port()
    server = uvicorn.Server(
        uvicorn.Config(
            app,
            host="127.0.0.1",
            port=port,
            log_config=None,
            access_log=False,
            ws_ping_interval=None,
            ws_max_size=1 << 20,
        )
    )
    serving = asyncio.create_task(server.serve())
    try:
        while not server.started:  # uvicorn offers no event for it
            if serving.done():
                raise MeasureError("the local socket for the measured call did not open")
            await asyncio.sleep(0.01)
        phone = Phone(
            f"ws://127.0.0.1:{port}/ws/plivo",
            lines,
            turns,
            answered=lambda since: answer_since(answered, since),
        )
        await ring_on_a_thread(phone)
        with suppress(TimeoutError):
            await asyncio.wait_for(answered.done.wait(), 20)
    finally:
        server.should_exit = True
        with suppress(TimeoutError):
            await asyncio.wait_for(serving, 10)
        await api.aclose()
    return phone, answered


def match_turns(
    phone: Phone, timings: Sequence[TurnTiming], zero: float, lines: Sequence[SpokenLine]
) -> list[TurnRecord]:
    """Each line the phone said, with the turn the loop took for it: the last one whose caller
    stop falls between the line's start and the next one's."""
    records: list[TurnRecord] = []
    for number, said in enumerate(phone.log):
        line = lines[number % len(lines)].line
        record = TurnRecord(line.text, line.language)
        end = phone.log[number + 1].started_at if number + 1 < len(phone.log) else float("inf")
        taken = [
            t
            for t in timings
            if t.caller_stopped_ms is not None
            and said.started_at <= zero + t.caller_stopped_ms / 1000 < end
        ]
        if taken:
            answered = [t for t in taken if t.answer_audio_ms is not None]
            record.timing = (answered or taken)[-1]
            record.extra_turns = len(taken) - 1
            if said.stopped_at is not None and record.timing.caller_stopped_ms is not None:
                placed = zero + record.timing.caller_stopped_ms / 1000
                record.stop_estimate_offset_ms = round((placed - said.stopped_at) * 1000)
        if said.stopped_at is not None and said.first_sound_at is not None:
            record.phone_first_audio_ms = round((said.first_sound_at - said.stopped_at) * 1000)
        records.append(record)
    return records


# -- one run -------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Options:
    turns: int = 10
    request: MeasureRequest = field(default_factory=MeasureRequest)
    where: str = "unstated"
    confirmed: bool = False
    network: bool = True
    shapes: bool = False


def machine(where: str) -> dict[str, Any]:
    return {
        "where": where,
        "hostname": socket.gethostname(),
        "platform": platform.platform(),
        "cpus": os.cpu_count(),
        "python": platform.python_version(),
        "pipecat": metadata.version("pipecat-ai"),
    }


Say = Callable[[str], Awaitable[None]]


async def measure(cfg: WorkerSettings, options: Options, say: Say) -> dict[str, Any] | None:
    """One run. Says what it will spend; with `confirmed` runs it and returns the report, else
    returns None having spent nothing."""
    session = await fetch_session(cfg, options.request)
    if options.shapes:
        return await measure_shapes(cfg, session, options, say)
    lines = caller_lines(session.speaking.language)
    prompt_tokens = await count_prompt(session, cfg)
    spend = spend_before(session, lines, options.turns, prompt_tokens)
    await say(spend_text(session, spend, options.turns))
    if not options.confirmed:
        await say("Nothing was spent. Run it again with --yes to measure.")
        return None
    sent = what_is_sent(cfg, session)
    probes = await probe_all(targets(cfg)) if options.network else []
    await say(f"Making {len(lines)} caller lines in the agent's voice.")
    spoken = await speak_lines(cfg, session, lines)
    voices = {}
    if _side_by_side(session):
        await say("Timing the Gnani voice and its Sarvam stand-in alone.")
        links: dict[str, Callable[[], VoiceLink]] = {
            "gnani": lambda: gnani_link(cfg, session),
            "sarvam": lambda: stand_in_link(cfg, session),
        }
        voices = await time_voices(links, lines)
    await say(f"Calling the loop: the opening, then {options.turns} turns.")
    began = datetime.now(UTC)
    phone, answered = await run_call(cfg, session, spoken, options.turns)
    if answered.call is None:
        raise MeasureError("the loop never took the measured call")
    if not phone.opened:
        raise MeasureError("the agent never said its opening; the loop's log says why")
    ledger = answered.call.ledger
    turns = match_turns(phone, ledger.timings, answered.zero, spoken)
    used = ledger.spend
    return report(
        turns=turns,
        probes=probes,
        about={
            "measured_at_utc": began.isoformat(timespec="seconds"),
            "machine": machine(options.where),
            "providers": {
                "hearing": {"provider": session.hearing.provider, "model": session.hearing.model},
                "thinking": {"provider": "google", "model": session.thinking.model},
                "voice": {
                    "provider": session.speaking.provider,
                    "model": session.speaking.model,
                    "voice": session.speaking.voice,
                    "language": session.speaking.language,
                },
                "turn_taking": session.turn_taking.mode,
                "early_answers": session.turn_taking.early_answers,
                "silence_ms": session.hearing.silence_ms,
                "sent": sent,
            },
            "prompt_tokens_counted": prompt_tokens,
            "lines": [
                {"text": s.line.text, "language": s.line.language, "seconds": round(s.seconds, 2)}
                for s in spoken
            ],
            "voices_alone": voices,
            "turns_asked": options.turns,
            "turns_said": len(phone.log),
            "end_reason": answered.call.conductor.end_reason,
            "spend": {
                "voice_characters_for_lines": spend.voice_characters,
                "voice_characters_side_by_side": spend.side_by_side_characters,
                "voice_characters_by_agent": used.spoken_characters,
                "hearing_seconds": round(used.heard_seconds, 1),
                "input_tokens": used.input_tokens,
                "cached_input_tokens": used.cached_input_tokens,
                "output_tokens": used.output_tokens,
            },
        },
    )


async def measure_shapes(
    cfg: WorkerSettings, session: VoiceSession, options: Options, say: Say
) -> dict[str, Any] | None:
    count = requests_made(session)
    await say(
        f"This asks {session.thinking.model} {count} short questions on our own key, one for each "
        "model with the whole instructions, and nothing of the voice or the hearing."
    )
    if not session.tools:
        await say(
            "Our API sent none of the business's tools: it is older than this check, so only the "
            "loop's own are asked about."
        )
    if not options.confirmed:
        await say("Nothing was spent. Run it again with --yes to ask.")
        return None
    return shapes_report(await check_shapes(cfg, session))


def summary(result: Mapping[str, Any]) -> str:
    """The table, with what it ran on and what it spent above it."""
    if "shapes" in result:
        return shapes_table(dict(result))
    from voice_worker.latency import Figures

    providers, spend = result["providers"], result["spend"]
    found = {
        key: Figures(**{k: v for k, v in leg.items() if k != "label"}) if leg.get("n") else None
        for key, leg in result["legs"].items()
    }
    probes = [
        Probe(**{k: v for k, v in entry.items() if k != "figures"}) for entry in result["network"]
    ]
    voice = providers["voice"]
    head = [
        f"Measured {result['measured_at_utc']} on {result['machine']['hostname']} "
        f"({result['machine']['where']}), pipecat {result['machine']['pipecat']}",
        f"hearing {providers['hearing']['model']}, thinking {providers['thinking']['model']}, "
        f"voice {voice['provider']} {voice['model']} {voice['voice']} ({voice['language']}), "
        f"turns by {providers['turn_taking']}, silence {providers['silence_ms']} ms",
        f"turns said {result['turns_said']} of {result['turns_asked']}; "
        f"instructions {result['prompt_tokens_counted']} tokens (Google's count)",
        f"spent: {spend['hearing_seconds']} s heard, {spend['input_tokens']:,} input tokens "
        f"({spend['cached_input_tokens']:,} cached), {spend['output_tokens']:,} output tokens, "
        f"{spend['voice_characters_by_agent'] + spend['voice_characters_for_lines']:,} characters "
        "spoken",
        "",
    ]
    # Absent from a remote loop on an image older than this one.
    held = result.get("voices_alone")
    alone = ["", voices_table(held)] if held else []
    tail = [*alone, "", "NOT MEASURED:", *(f"- {item}" for item in result["not_measured"])]
    tail += ["", "FROM REAL CALLS:", result["from_real_calls"]]
    return "\n".join([*head, table(found, probes), *tail])


# -- Pipecat Cloud -----------------------------------------------------------------------------


def is_measure(body: Any) -> TypeGuard[Mapping[str, Any]]:
    """A session Pipecat Cloud started for the measure rather than for a call."""
    return isinstance(body, Mapping) and isinstance(body.get("measure"), Mapping)


def options_of(asked: Mapping[str, Any]) -> Options:
    turns = int(asked.get("turns", 10))
    if not 1 <= turns <= TURNS_MOST:
        raise MeasureError(f"turns must be 1 to {TURNS_MOST}")
    return Options(
        turns=turns,
        request=MeasureRequest.model_validate(asked.get("request") or {}),
        where=str(asked.get("where") or "pipecat-cloud"),
        confirmed=bool(asked.get("confirmed")),
        shapes=bool(asked.get("shapes")),
        network=bool(asked.get("network", True)),
    )


async def measure_for_a_client(
    websocket: WebSocket, body: Mapping[str, Any], cfg: WorkerSettings
) -> None:
    """The measure inside a Pipecat Cloud session. The client's first message must carry the
    loop's own secret, so that nobody who finds the address can spend on our keys."""

    async def send(message: dict[str, Any]) -> None:
        await websocket.send_text(json.dumps(message, ensure_ascii=False))

    try:
        first = json.loads(await asyncio.wait_for(websocket.receive_text(), 10))
        presented = str(first.get("token", "")).encode()
        if not hmac.compare_digest(presented, cfg.worker_api_token.get_secret_value().encode()):
            logger.warning("measure_refused")
            await send({"error": "refused"})
            return
        logger.info("measure_started")
        result = await measure(cfg, options_of(body["measure"]), lambda text: send({"note": text}))
        await send({"result": result})
    except MeasureError as exc:
        await send({"error": str(exc)})
    except Exception as exc:
        logger.opt(exception=exc).error("measure_failed")
        await send({"error": type(exc).__name__})
    finally:
        with suppress(RuntimeError):
            await websocket.close()


def remote_address(url: str, options: Options) -> str:
    """The generic endpoint with the options as Pipecat Cloud takes a body: base64 JSON in
    `body`, URL-encoded (`pipecat-cloud_guides_generic-websocket.md`). No secret is in it."""
    asked = {
        "measure": {
            "turns": options.turns,
            "request": options.request.model_dump(mode="json", exclude_none=True),
            "where": options.where,
            "confirmed": options.confirmed,
            "shapes": options.shapes,
            "network": options.network,
        }
    }
    encoded = base64.b64encode(json.dumps(asked).encode()).decode()
    return f"{url}{'&' if urlsplit(url).query else '?'}{urlencode({'body': encoded})}"


async def measure_remotely(
    cfg: WorkerSettings, url: str, options: Options, say: Say
) -> dict[str, Any] | None:
    # A copy there may have to start first.
    async with websockets.connect(
        remote_address(url, options),
        max_size=None,
        open_timeout=START_LIMIT_S,
        ping_interval=None,
    ) as socket_:
        await socket_.send(json.dumps({"token": cfg.worker_api_token.get_secret_value()}))
        async for raw in socket_:
            message = json.loads(raw)
            if "note" in message:
                await say(str(message["note"]))
            elif "error" in message:
                raise MeasureError(f"the session answered: {message['error']}")
            elif "result" in message:
                result = message["result"]
                return dict(result) if isinstance(result, Mapping) else None
    raise MeasureError("the session closed without a result")


# -- the command ---------------------------------------------------------------------------------


def _arguments(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m voice_worker.measure",
        description="Measure how long the call loop takes to answer, on this machine.",
    )
    parser.add_argument("--turns", type=int, default=10, help=f"caller lines, 1 to {TURNS_MOST}")
    parser.add_argument("--rung", choices=("clear", "studio"), help="the voice rung to measure")
    parser.add_argument("--voice", help="our catalogue id of an offered voice")
    parser.add_argument(
        "--language", help="BCP-47, such as te-IN; the platform default if left out"
    )
    parser.add_argument("--where", default="unstated", help="where this runs, for the report")
    parser.add_argument("--out", default="-", help="the JSON report's file; - is standard output")
    parser.add_argument("--no-network", action="store_true", help="skip the connection times")
    parser.add_argument("--remote", help="a Pipecat Cloud generic WebSocket address to run it in")
    parser.add_argument(
        "--shapes", action="store_true", help="only ask whether Google takes our requests"
    )
    parser.add_argument("--yes", action="store_true", help="spend what it says and run it")
    found = parser.parse_args(argv)
    if not 1 <= found.turns <= TURNS_MOST:
        parser.error(f"--turns must be 1 to {TURNS_MOST}")
    return found


async def _main(argv: Sequence[str] | None) -> int:
    args = _arguments(argv)
    cfg = settings()
    options = Options(
        turns=args.turns,
        request=MeasureRequest(
            rung=args.rung,
            voice_id=args.voice,
            language=args.language,
            tools=True if args.shapes else None,
        ),
        shapes=args.shapes,
        where=args.where,
        confirmed=args.yes,
        network=not args.no_network,
    )

    async def say(text: str) -> None:
        print(text, file=sys.stderr, flush=True)

    try:
        if args.remote:
            result = await measure_remotely(cfg, args.remote, options, say)
        else:
            result = await measure(cfg, options, say)
    except MeasureError as exc:
        print(f"measure failed: {exc}", file=sys.stderr)
        return 1
    if result is None:
        return 0
    print(summary(result), file=sys.stderr)
    refused = int(result.get("refused", 0))
    written = json.dumps(result, ensure_ascii=False, indent=2)
    if args.out == "-":
        print(written)
    else:
        await asyncio.to_thread(Path(args.out).write_text, written + "\n", encoding="utf-8")
        print(f"report written to {args.out}", file=sys.stderr)
    return 1 if refused else 0


def main(argv: Sequence[str] | None = None) -> int:
    # Our records only, at warnings: the table is what the operator reads.
    set_up_logging("WARNING")
    return asyncio.run(_main(argv))


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "CallerLine",
    "MeasureError",
    "Options",
    "Phone",
    "QuietApi",
    "SpokenLine",
    "Target",
    "caller_lines",
    "fetch_session",
    "is_measure",
    "match_turns",
    "measure",
    "measure_for_a_client",
    "measure_remotely",
    "probe",
    "remote_address",
    "shaped",
    "spend_before",
    "summary",
    "targets",
    "what_is_sent",
]
