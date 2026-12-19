"""A phone on the other end: a carrier's websocket client that streams and listens in real time."""

from __future__ import annotations

import asyncio
import base64
import json
import time
from collections import deque
from contextlib import suppress
from typing import Any, Literal
from urllib.parse import urlencode

import websockets
from pipecat.audio import g711

from voice_worker_tests.doubles import RATE, tone

_SILENCE = bytes(RATE * 2 // 50)
#: Less than this is not the agent speaking: the piece being written when a caller cuts in is
#: still sent after the carrier is told to drop the rest (Pipecat's `handle_interruptions`).
_SPEECH_BYTES = RATE * 2 // 10


def claim_query(claim: str, signature: str = "signed") -> str:
    """The `body` value our API puts in the stream address (`carriers.stream_address`)."""
    raw = json.dumps({"c": claim, "s": signature}, separators=(",", ":")).encode()
    return urlencode({"body": base64.urlsafe_b64encode(raw).decode()})


def short_claim(claim: str, signature: str = "signed") -> dict[str, str]:
    """The one parameter an Exotel address carries instead (the same function)."""
    return {"c": f"{claim}.{signature}"}


class FakePhone:
    """Streams 20 ms of sound at a time, silence included, as both carriers do."""

    def __init__(
        self,
        base: str,
        key: str,
        *,
        carrier: Literal["plivo", "exotel"] = "plivo",
        query: str | None = None,
        parameters: dict[str, str] | None = None,
        url: str | None = None,
        call_id: str | None = None,
        caller: str = "+919876543210",
        called: str = "+918047491899",
        headers: dict[str, str] | None = None,
        waited_s: float = 0.0,
    ) -> None:
        #: How long the caller was on a line nobody had taken yet, talking until the last second and
        #: a half of it. The phone company kept all of it.
        self.waited_s = waited_s
        if query is None:
            query = claim_query(key) if carrier == "plivo" else urlencode(short_claim(key))
        #: A whole address our API wrote, or one made here for a double of it.
        self.url = url or f"{base}/ws/{carrier}?{query}"
        self.call_id = call_id or f"{carrier}-{key}"
        self.caller, self.called = caller, called
        #: What Exotel gives back in its first message.
        self.parameters = parameters or {}
        self.key = key
        self.carrier = carrier
        #: What the carrier sends with its request to open the socket (Plivo's signature).
        self.headers = headers or {}
        self.closed = asyncio.Event()
        self.received = bytearray()
        #: When each piece of it came.
        self.arrivals: list[float] = []
        self.clears: list[int] = []
        self.chunk_sizes: set[int] = set()
        self.first_sound_at: float | None = None
        self.last_sound_at = 0.0
        self.connected_at = 0.0
        self._speech: deque[bytes] = deque()
        self._tasks: list[asyncio.Task[None]] = []
        self._socket: Any = None

    async def connect(self) -> None:
        self._socket = await websockets.connect(
            self.url, max_size=None, additional_headers=self.headers
        )
        self.connected_at = time.monotonic()
        if self.carrier == "exotel":
            await self._socket.send(json.dumps({"event": "connected"}))
        await self._socket.send(json.dumps(self._start()))
        pieces = round(self.waited_s / 0.02)
        for left in range(pieces, 0, -1):
            sound = tone(0.02).ljust(len(_SILENCE), b"\0") if left > 75 else _SILENCE
            await self._socket.send(self._media(sound, ago_s=left * 0.02))
        self._tasks = [
            asyncio.create_task(self._stream()),
            asyncio.create_task(self._listen()),
        ]

    def _start(self) -> dict[str, Any]:
        if self.carrier == "plivo":
            start = {
                "callId": self.call_id,
                "streamId": f"stream-{self.key}",
                "accountId": "MA",
                "tracks": ["inbound"],
                "mediaFormat": {"encoding": "audio/x-mulaw", "sampleRate": RATE},
            }
            return {"event": "start", "sequenceNumber": 1, "start": start, "extra_headers": ""}
        start = {
            "stream_sid": f"stream-{self.key}",
            "call_sid": self.call_id,
            "account_sid": "AC",
            "from": self.caller,
            "to": self.called,
            "custom_parameters": self.parameters,
            "media_format": {"encoding": "audio/x-raw", "sample_rate": str(RATE)},
        }
        return {"event": "start", "stream_sid": f"stream-{self.key}", "start": start}

    def _media(self, pcm: bytes, *, ago_s: float = 0.0) -> str:
        if self.carrier == "plivo":
            payload = base64.b64encode(g711.pcm_to_ulaw(pcm)).decode()
            media = {"track": "inbound", "chunk": 1, "payload": payload}
            media["timestamp"] = str(round((time.time() - ago_s) * 1000))
            return json.dumps({"event": "media", "streamId": f"stream-{self.key}", "media": media})
        payload = base64.b64encode(pcm).decode()
        return json.dumps(
            {"event": "media", "stream_sid": f"stream-{self.key}", "media": {"payload": payload}}
        )

    async def _stream(self) -> None:
        # 20 ms from Plivo, 100 ms from Exotel.
        per_message = 1 if self.carrier == "plivo" else 5
        due = time.monotonic()
        with suppress(websockets.ConnectionClosed):
            while True:
                frames = [
                    self._speech.popleft() if self._speech else _SILENCE for _ in range(per_message)
                ]
                await self._socket.send(self._media(b"".join(frames)))
                due += 0.02 * per_message
                await asyncio.sleep(max(0.0, due - time.monotonic()))

    async def _listen(self) -> None:
        with suppress(websockets.ConnectionClosed):
            async for raw in self._socket:
                message = json.loads(raw)
                if message["event"] in ("clearAudio", "clear"):
                    self.clears.append(len(self.received))
                    continue
                sound = base64.b64decode(message["media"]["payload"])
                if self.carrier == "plivo":
                    sound = g711.ulaw_to_pcm(sound)
                self.chunk_sizes.add(len(sound))
                self.received.extend(sound)
                self.last_sound_at = time.monotonic()
                self.arrivals.append(self.last_sound_at)
                self.first_sound_at = self.first_sound_at or self.last_sound_at
        self.closed.set()

    def say(self, seconds: float = 1.0) -> None:
        """Speak for this long, starting now. What was said is whatever the hearing double
        was given."""
        sound = tone(seconds)
        size = len(_SILENCE)
        self._speech.extend(
            sound[i : i + size].ljust(size, b"\0") for i in range(0, len(sound), size)
        )

    @property
    def heard_seconds(self) -> float:
        return len(self.received) / (RATE * 2)

    async def until_agent_stops(self, quiet_s: float = 0.6, limit_s: float = 20.0) -> None:
        """Until the agent has said something since now and then fallen quiet."""
        before = len(self.received)
        until = time.monotonic() + limit_s
        while time.monotonic() < until:
            spoke = len(self.received) - before >= _SPEECH_BYTES
            if spoke and time.monotonic() - self.last_sound_at >= quiet_s:
                return
            await asyncio.sleep(0.02)
        raise AssertionError("the agent never finished speaking")

    async def until_agent_speaks(self, limit_s: float = 10.0) -> None:
        before = len(self.received)
        until = time.monotonic() + limit_s
        while time.monotonic() < until:
            if len(self.received) - before >= _SPEECH_BYTES:
                return
            await asyncio.sleep(0.01)
        raise AssertionError("the agent never spoke")

    async def press(self, keys: str) -> None:
        """Keys on the phone's keypad, one message each, as both carriers send them."""
        stream = "streamId" if self.carrier == "plivo" else "stream_sid"
        for key in keys:
            message = {"event": "dtmf", stream: f"stream-{self.key}", "dtmf": {"digit": key}}
            await self._socket.send(json.dumps(message))
            await asyncio.sleep(0.15)

    async def stop_message(self) -> None:
        """Exotel's word that the call is over, with the socket left open."""
        await self._socket.send(json.dumps({"event": "stop", "stop": {"reason": "callended"}}))

    def stop_streaming(self) -> None:
        self._tasks[0].cancel()

    async def hang_up(self) -> None:
        if self._socket is not None:
            await self._socket.close()
        for task in self._tasks:
            task.cancel()
        self.closed.set()
