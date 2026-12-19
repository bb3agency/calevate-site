"""A carrier's audio stream: who is calling, whose call the address says it is, and the framing.

VERIFIED-VENDOR-DOCS, read 2 Dec 2026, under `own-loop-findings/2026-12-02/`:
`plivo/voice-agents_audio-streaming_concepts_audio-streaming-reference.md` and
`exotel/agentstream_websocket-protocol.md`.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import json
import time
from collections.abc import Awaitable, Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass, field
from typing import Any, Final, get_args
from urllib.parse import parse_qsl

from fastapi import WebSocket, WebSocketDisconnect
from loguru import logger
from pipecat.frames.frames import Frame
from pipecat.serializers.base_serializer import FrameSerializer
from pipecat.serializers.exotel import ExotelFrameSerializer
from pipecat.serializers.plivo import PlivoFrameSerializer
from pydantic import ValidationError
from whyb_shared.loop_places import shared_build
from whyb_shared.voice_session import (
    CarrierName,
    CarrierSignature,
    OpenSession,
    SpeechProvider,
)

from voice_worker.settings import SAMPLE_RATE

#: A carrier sends `start` as soon as its socket is open. Anything that does not is not one.
HANDSHAKE_TIMEOUT_S: Final = 5.0
#: Exotel greets with `connected` before `start`; nothing sends more than that.
_HANDSHAKE_MESSAGES: Final = 4
#: Audio out, in 10 ms steps per message. Exotel takes 3,200 bytes at the least, which at this
#: rate is 200 ms; Plivo has no such floor, and smaller is quicker to cut off.
_OUT_STEPS: Final[dict[CarrierName, int]] = {"plivo": 2, "exotel": 20}

#: A caller who waited longer than this for our loop spoke to nobody meanwhile. An ordinary call is
#: opened and its providers reached well inside it, and then nothing is left out: the "hello?" of
#: somebody we rang is what their opening waits for, and a mailbox's first words tell it from a
#: person.
_WAITED_S: Final = 5.0
#: After such a wait, sound is left out until a piece no older than this.
_LATE_S: Final = 1.0
#: Older than any call's audio can be (the claim in its address is good for as long,
#: `apps/api/reliability/call_claims.CLAIM_FRESH_S`): a stamp that says so is not a time.
_OLDEST_S: Final = 300.0
#: How much is left out before its pace is judged, and the share of its length it must have taken
#: to come to be somebody talking now.
_PACE_AFTER_S: Final = 0.5
_PACE_OF_SPEECH: Final = 0.5

OnStop = Callable[[], Awaitable[None]]


class NotACallError(Exception):
    """The socket did not open the way a carrier opens one."""


@dataclass(frozen=True, slots=True)
class CarrierStream:
    carrier: CarrierName
    stream_id: str
    call_id: str
    from_number: str = ""
    to_number: str = ""
    #: The address's parameters as Exotel gives them back in its first message.
    parameters: Mapping[str, Any] = field(default_factory=dict)

    @property
    def out_steps(self) -> int:
        return _OUT_STEPS[self.carrier]


def read_claim(body: Any) -> tuple[str, str]:
    """The claim and signature our API put in the stream address (`apps/api/engine/carriers.
    stream_address`): the `body` query value as it stands, or the object Pipecat Cloud's
    gateway made of it. Two empty strings when there is none; the API decides what that means."""
    if isinstance(body, str) and body:
        try:
            padded = body + "=" * (-len(body) % 4)
            body = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")))
        except (binascii.Error, ValueError):
            return "", ""
    if not isinstance(body, Mapping):
        return "", ""
    return str(body.get("c") or ""), str(body.get("s") or "")


def _short_claim(value: Any) -> tuple[str, str]:
    """The same two in Exotel's one parameter, `<claim>.<signature>`."""
    claim, dot, signature = value.partition(".") if isinstance(value, str) else ("", "", "")
    return (claim, signature) if dot else ("", "")


def _started(message: Mapping[str, Any]) -> CarrierStream | None:
    start = message.get("start")
    if message.get("event") != "start" or not isinstance(start, Mapping):
        return None
    if start.get("callId") and start.get("streamId"):
        return CarrierStream("plivo", str(start["streamId"]), str(start["callId"]))
    stream_id = start.get("stream_sid") or message.get("stream_sid")
    if start.get("call_sid") and stream_id:
        return CarrierStream(
            "exotel",
            str(stream_id),
            str(start["call_sid"]),
            str(start.get("from") or "")[:32],
            str(start.get("to") or "")[:32],
            _parameters(start.get("custom_parameters")),
        )
    return None


def _parameters(stated: Any) -> Mapping[str, Any]:
    """Exotel's page shows an object. Pipecat's own type for it allows the query as text."""
    if isinstance(stated, str):
        return dict(parse_qsl(stated.lstrip("?")))
    return stated if isinstance(stated, Mapping) else {}


async def shake_hands(websocket: WebSocket) -> CarrierStream:
    """Read up to the carrier's `start`. Which carrier it is comes from the message, because
    Pipecat Cloud hands over the socket without the path it was opened on."""
    try:
        async with asyncio.timeout(HANDSHAKE_TIMEOUT_S):
            for _ in range(_HANDSHAKE_MESSAGES):
                message = json.loads(await websocket.receive_text())
                stream = _started(message) if isinstance(message, dict) else None
                if stream is not None:
                    return stream
    except (TimeoutError, WebSocketDisconnect, ValueError, KeyError, RuntimeError) as exc:
        raise NotACallError from exc
    raise NotACallError


def carrier_signature(websocket: WebSocket) -> CarrierSignature:
    """Plivo's signature over the address it opened this socket at, for our API to check with the
    account key this loop does not hold. Plivo signs stream connections like its HTTP requests
    (plivo-python `plivo/utils/signature_v3.py`, "your audio stream ws:// / wss:// URL", read
    10 Dec 2026)."""
    headers = websocket.headers
    try:
        return CarrierSignature(
            query=websocket.url.query,
            nonce=headers.get("x-plivo-signature-v3-nonce", ""),
            signature=headers.get("x-plivo-signature-v3", ""),
            main_signature=headers.get("x-plivo-signature-ma-v3", ""),
        )
    except ValidationError as exc:
        raise NotACallError from exc


def open_request(
    stream: CarrierStream,
    body: Any,
    query: Mapping[str, Any],
    *,
    signed: CarrierSignature | None = None,
) -> OpenSession:
    """Where the claim is looked for, in order: what Exotel gave back, the address itself, and
    the `body` a Plivo address or Pipecat Cloud's gateway carries. Exotel may take parameters
    off the address it opens (`pipecat/pipecat_telephony_exotel-websockets.md`)."""
    claim, signature = _short_claim(stream.parameters.get("c"))
    if not claim:
        claim, signature = _short_claim(query.get("c"))
    if not claim:
        claim, signature = read_claim(body)
    try:
        return OpenSession(
            carrier=stream.carrier,
            carrier_call_id=stream.call_id,
            claim=claim,
            signature=signature,
            from_number=stream.from_number,
            to_number=stream.to_number,
            announces=True,
            carrier_signature=signed if stream.carrier == "plivo" else None,
            # Only our own server sees the carrier's request; Pipecat Cloud hands over the socket.
            place="own_server" if signed is not None else "pipecat_cloud",
            build=shared_build(),
            voices=list(get_args(SpeechProvider)),
        )
    except ValidationError as exc:
        raise NotACallError from exc


class LateAudio:
    """Leaves out what the caller said while nobody was there to hear it.

    Plivo streams from the moment it connects. Until our API has opened the call, and on Pipecat
    Cloud until a copy has started, that sound waits in the socket and then comes all at once: heard
    then, an old "hello?" cuts the agent's opening off or is answered as a turn, and puts the
    recording's two sides apart. Plivo stamps each piece with the time in milliseconds, so after a
    long wait (`_WAITED_S`) what is old is left out until the first piece that is not, and nothing
    is ever left out after that: a network that stalls later in the call loses no word.

    A clock that is wrong must not make the agent deaf. Sound that has been waiting comes far faster
    than it was spoken; sound that comes at the pace of speech is live whatever its stamp says."""

    def __init__(self, *, now: Callable[[], float] = time.time) -> None:
        self._now = now
        self._over = False
        self._from: float | None = None
        self._left_out_s = 0.0

    @property
    def over(self) -> bool:
        return self._over

    @property
    def left_out_ms(self) -> int:
        return round(self._left_out_s * 1000)

    def is_old(self, stamp: object, seconds: float) -> bool:
        if self._over:
            return False
        now = self._now()
        age = self._age_s(stamp, now)
        oldest_kept = _WAITED_S if self._from is None else _LATE_S
        self._from = now if self._from is None else self._from
        live = (
            self._left_out_s >= _PACE_AFTER_S
            and now - self._from >= self._left_out_s * _PACE_OF_SPEECH
        )
        if age is None or not oldest_kept < age <= _OLDEST_S or live:
            self._over = True
            if self._left_out_s:
                logger.bind(ms=self.left_out_ms).info("late_audio_left_out")
            return False
        self._left_out_s += seconds
        return True

    @staticmethod
    def _age_s(stamp: object, now: float) -> float | None:
        try:
            return now - int(str(stamp)) / 1000
        except ValueError:
            return None


class _Plivo(PlivoFrameSerializer):
    """Plivo's framing, without its hang-up request: closing the stream ends the call
    (`plivo/voice-agents_audio-streaming_xml_stream.md`, "Keep Call Alive"), so the loop holds
    no carrier credential."""

    def __init__(self, stream: CarrierStream, late: LateAudio) -> None:
        self._late = late
        super().__init__(
            stream_id=stream.stream_id,
            call_id=stream.call_id,
            params=PlivoFrameSerializer.InputParams(auto_hang_up=False),
        )

    async def deserialize(self, data: str | bytes) -> Frame | None:
        # Parsed twice only until the caller is heard live.
        if not self._late.over:
            with suppress(ValueError, AttributeError, TypeError):
                message = json.loads(data)
                if message.get("event") == "media":
                    media = message["media"] if isinstance(message.get("media"), dict) else {}
                    seconds = len(str(media.get("payload") or "")) * 3 / 4 / SAMPLE_RATE
                    if self._late.is_old(media.get("timestamp"), seconds):
                        return None
        return await super().deserialize(data)


class _Exotel(ExotelFrameSerializer):
    """Exotel's framing. It says `stop` when the call is over and may leave the socket open."""

    def __init__(self, stream: CarrierStream, on_stop: OnStop) -> None:
        super().__init__(stream_sid=stream.stream_id, call_sid=stream.call_id)
        self._on_stop = on_stop

    async def deserialize(self, data: str | bytes) -> Frame | None:
        # Only a short message is parsed twice; the rest is audio.
        if len(data) < 1000:
            with suppress(ValueError, AttributeError):
                if json.loads(data).get("event") == "stop":
                    await self._on_stop()
                    return None
        return await super().deserialize(data)


def framing(stream: CarrierStream, on_stop: OnStop, late: LateAudio) -> FrameSerializer:
    return _Plivo(stream, late) if stream.carrier == "plivo" else _Exotel(stream, on_stop)


__all__ = [
    "CarrierStream",
    "LateAudio",
    "NotACallError",
    "carrier_signature",
    "framing",
    "open_request",
    "read_claim",
    "shake_hands",
]
