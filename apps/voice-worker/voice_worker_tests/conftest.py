"""The real server on a port of its own, with a local double behind every address it calls."""

from __future__ import annotations

import asyncio
import hashlib
import itertools
import socket
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any, Literal

import pytest
import pytest_asyncio
import uvicorn
from serve import Board, DrainingServer, build_app
from voice_worker.providers import _gemini
from voice_worker.settings import WorkerSettings
from voice_worker.warm_up import warm_up
from whyb_shared.engine import PLATFORM_DEFAULT_LLM_MODEL

from voice_worker_tests.doubles import CallWorld, Reply, World, build
from voice_worker_tests.fake_carrier import FakePhone

PROMPT = "You answer the phone for a shop. Keep replies short."
OPENING = "Hello, this is the shop. How can I help you today?"


_VOICES = {
    "sarvam": ("bulbul:v4-flash", "kavitha_te_conversation"),
    "cartesia": ("sonic-3.6", "voice-1"),
    "gnani": ("timbre-v3.0", "Lakshmi"),
}


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def worker_settings(doubles: str, **over: Any) -> WorkerSettings:
    ws = doubles.replace("http", "ws")
    values: dict[str, Any] = {
        "worker_api_base_url": doubles,
        "worker_api_token": "t" * 32,
        "max_calls": 50,
        "drain_seconds": 10,
        "hearing_url": f"{ws}/hearing",
        "sarvam_speech_url": f"{ws}/sarvam-speech",
        "hearing_http_url": f"{doubles}/hearing-http",
        "sarvam_speech_http_url": f"{doubles}/sarvam-speech-http",
        "cartesia_speech_url": f"{ws}/cartesia-speech",
        "cartesia_speech_http_url": f"{doubles}/cartesia-speech-http",
        "gnani_speech_url": f"{ws}/gnani-speech",
        "gnani_speech_http_url": f"{doubles}/gnani-speech-http",
        "thinking_url": doubles,
    }
    return WorkerSettings(**{**values, **over})


def session_for(key: str, doubles: str, **over: Any) -> dict[str, Any]:
    """A `VoiceSession` as our API would send it. `manners`, `speaking` and the other parts may
    be given in pieces."""
    speaking_on = over.pop("voice", "sarvam")
    session: dict[str, Any] = {
        "engine_call_id": f"pipecat:t:{key}",
        "direction": "inbound",
        "system_prompt": PROMPT,
        "prompt_sha256": hashlib.sha256(PROMPT.encode()).hexdigest(),
        "first_words": OPENING,
        "hearing": {
            "model": "saaras:v4",
            "language": "te-IN",
            "keyterms": ["Varsha"],
            "silence_ms": 250,
        },
        "thinking": {"model": PLATFORM_DEFAULT_LLM_MODEL, "temperature": 0.3, "max_tokens": 300},
        "speaking": {
            "provider": speaking_on,
            "model": _VOICES[speaking_on][0],
            "voice": _VOICES[speaking_on][1],
            "language": "te-IN",
            "speed": 1.1,
        },
        "keys": dict.fromkeys(("sarvam", "google", "cartesia", "gnani"), f"key-{key}"),
        "manners": {
            "max_call_seconds": 600,
            "end_when_finished": True,
            "interrupt_words": 2,
            "filler_after_ms": 1500,
        },
        "recording_url": f"{doubles}/recordings/{key}",
        # Each file asks about one thing. With all of it off the loop says what the model wrote,
        # which is what the others expect; what is stopped is `voice_worker_stops_test.py`'s.
        "speech": {"repeats": False, "steps": False, "wording": False, "guesses": False},
    }
    for name, value in over.items():
        if isinstance(value, dict) and isinstance(session.get(name), dict):
            session[name] = {**session[name], **value}
        else:
            session[name] = value
    return session


@dataclass
class Stand:
    """One running server and the world behind it."""

    world: World
    doubles: str
    address: str
    board: Board
    server: DrainingServer
    numbers: Any = field(default_factory=itertools.count)
    phones: list[FakePhone] = field(default_factory=list)

    def call(
        self, *replies: Reply | str, words: tuple[str, ...] = (), **session: Any
    ) -> tuple[str, CallWorld]:
        key = f"c{next(self.numbers)}"
        world = CallWorld(session=session_for(key, self.doubles, **session))
        world.words.extend(words)
        world.replies.extend(Reply([r]) if isinstance(r, str) else r for r in replies)
        self.world.calls[key] = world
        return key, world

    async def phone(
        self,
        key: str,
        carrier: Literal["plivo", "exotel"] = "plivo",
        query: str | None = None,
        parameters: dict[str, str] | None = None,
        headers: dict[str, str] | None = None,
        waited_s: float = 0.0,
    ) -> FakePhone:
        phone = FakePhone(
            self.address,
            key,
            carrier=carrier,
            query=query,
            parameters=parameters,
            headers=headers,
            waited_s=waited_s,
        )
        self.phones.append(phone)
        await phone.connect()
        return phone


async def report_of(call: CallWorld, limit_s: float = 15.0) -> dict[str, Any]:
    """The one report of a call, with a moment for a second one to turn up."""
    for _ in range(int(limit_s / 0.05)):
        if call.reports:
            await asyncio.sleep(0.2)
            assert len(call.reports) == 1, "a call is reported once"
            return call.reports[0]
        await asyncio.sleep(0.05)
    raise AssertionError("no report arrived")


def said_by(report: dict[str, Any], speaker: str) -> list[str]:
    return [turn["text"] for turn in report["turns"] if turn["speaker"] == speaker]


async def _serving(server: uvicorn.Server) -> asyncio.Task[None]:
    task = asyncio.create_task(server.serve())
    while not server.started:  # noqa: ASYNC110 - uvicorn offers no event for it
        await asyncio.sleep(0.01)
    return task


async def start_stand(**over: Any) -> tuple[Stand, list[tuple[uvicorn.Server, asyncio.Task[None]]]]:
    world = World()
    doubles_port, port = free_port(), free_port()
    doubles = f"http://127.0.0.1:{doubles_port}"
    behind = uvicorn.Server(
        uvicorn.Config(
            build(world), host="127.0.0.1", port=doubles_port, log_config=None, access_log=False
        )
    )
    cfg = worker_settings(doubles, **over)
    board = Board(cfg.max_calls)
    server = DrainingServer(
        uvicorn.Config(
            build_app(cfg, board),
            host="127.0.0.1",
            port=port,
            log_config=None,
            access_log=False,
            ws_ping_interval=None,
        ),
        board,
        cfg.drain_seconds,
    )
    running = [(behind, await _serving(behind)), (server, await _serving(server))]
    return Stand(world, doubles, f"ws://127.0.0.1:{port}", board, server), running


@pytest.fixture(scope="session", autouse=True)
def _warmed_up() -> None:
    """As `serve` starts: without it the first call of the run is slow as none is in service."""
    warm_up()


@pytest_asyncio.fixture
async def stand() -> AsyncIterator[Stand]:
    made, running = await start_stand()
    yield made
    for phone in made.phones:
        await phone.hang_up()
    for server, task in reversed(running):
        server.should_exit = True
        await asyncio.wait_for(task, 10)
    # A client is kept per key and address for the life of the process, on the event loop that
    # made it. A later test that drew this port would be given it and lose every reply.
    _gemini.cache_clear()
