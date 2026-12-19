"""Local stand-ins for everything a call talks to, on one port, speaking each side's real wire.

Each provider's messages follow its page under `own-loop-findings/2026-12-02/`. A call is told
apart by its provider key (`key-<call>`), so one process of doubles serves any number of calls
at once, which the load test needs. The caller "speaks" a tone; `Hearing` finds it by its
loudness and answers with the words the test queued for it.

Run alone for the load test: `python -m voice_worker_tests.doubles 9000`.
"""

from __future__ import annotations

import asyncio
import base64
import io
import json
import math
import re
import struct
import sys
import time
import wave
from collections import defaultdict, deque
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from email import message_from_bytes
from email.policy import HTTP
from typing import Any

from fastapi import FastAPI, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse, StreamingResponse

RATE = 8000
#: What our API says when a hand-over finds nobody.
NOBODY_FREE = "Nobody is free to take the call now. Offer a call back."
#: How fast the stand-in voices speak, in characters a second.
VOICE_CHARS_PER_S = 20.0
#: A voice makes 200 ms of sound in this long: faster than it is heard, as the real ones are.
_PIECE_S = 0.12
#: Our loop asks a silent model again after this, less a moment (`providers.FIRST_WORDS_S`).
_GIVEN_UP_S = 2.8


def tone(seconds: float, *, hertz: float = 300.0, loud: int = 8000) -> bytes:
    count = int(RATE * seconds)
    step = 2 * math.pi * hertz / RATE
    return struct.pack(f"<{count}h", *(int(loud * math.sin(step * i)) for i in range(count)))


def form_parts(content_type: str, body: bytes) -> dict[str, bytes]:
    """A multipart body's parts by name. The loop has no use for the library that reads one."""
    head = f"Content-Type: {content_type}\r\n\r\n".encode()
    parts = message_from_bytes(head + body, policy=HTTP).iter_parts()
    return {
        str(part.get_param("name", header="content-disposition")): part.get_payload(decode=True)
        for part in parts
    }


def loud(pcm: bytes) -> bool:
    """Whether a chunk holds the caller's tone. Every eighth sample is plenty."""
    samples = struct.unpack(f"<{len(pcm) // 2}h", pcm[: len(pcm) // 2 * 2])[::8]
    return max((abs(s) for s in samples), default=0) > 1000


@dataclass
class Reply:
    """One answer of the model: its text in pieces, then what it calls."""

    pieces: list[str] = field(default_factory=list)
    calls: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    #: Before the first piece, and between pieces.
    wait_s: float = 0.05
    gap_s: float = 0.02
    status: int = 200


@dataclass
class CallWorld:
    """What the test decides about one call and what the doubles saw of it."""

    session: dict[str, Any]
    words: deque[str] = field(default_factory=deque)
    replies: deque[Reply] = field(default_factory=deque)
    #: From the end of speech to the final words, and the partial ones when they differ from them.
    final_wait_s: float = 0.03
    partial_words: str = ""
    #: Asked to find the language itself, what the hearing says each turn was in; and what the same
    #: sound is heard as when it is told, how long that takes, and what it was sent.
    heard_in: deque[str] = field(default_factory=deque)
    heard_again: str = ""
    heard_again_wait_s: float = 0.0
    heard_again_status: int = 200
    sent_again: list[dict[str, Any]] = field(default_factory=list)
    #: Partial words sent once more just after the end of speech.
    late_words: str = ""
    #: A noise behind the caller: the hearing takes it for speech until it stops.
    noisy: bool = False
    #: What the model says of a caller who may not have finished, and how long it takes.
    finished: deque[str] = field(default_factory=deque)
    finished_wait_s: float = 0.05
    checked: list[str] = field(default_factory=list)
    #: What the mailbox check is answered, "conversation" or "voicemail", and what it was asked.
    machine: deque[str] = field(default_factory=deque)
    machine_asked: list[dict[str, Any]] = field(default_factory=list)
    tool_answers: dict[str, Any] = field(default_factory=dict)
    tool_wait_s: float = 0.0
    hand_over_status: int = 200
    hand_over_wait_s: float = 0.0
    #: What each hand-over asked for.
    hand_over_asks: list[dict[str, Any]] = field(default_factory=list)
    #: The carrier moves the caller only once our loop has left.
    hand_over_closes: bool = False
    #: Failures, each consumed as it happens.
    drop_hearing: int = 0
    refuse_hearing: bool = False
    silent_speech: int = 0
    drop_speech: int = 0
    refuse_speech: bool = False
    refuse_speech_http: bool = False
    #: Cartesia alone refuses, so a Sarvam voice still speaks.
    refuse_studio: bool = False
    #: What the Gnani double does, each consumed as it happens: the HTTP status it refuses the next
    #: sockets with, how long before the first sound of the next pieces (None: never a sound), an
    #: error in their place, the socket closed after this much of their sound has been sent.
    gnani_refuses: deque[int] = field(default_factory=deque)
    gnani_waits: deque[float | None] = field(default_factory=deque)
    gnani_errors: int = 0
    gnani_drops: deque[float] = field(default_factory=deque)
    #: Silence in front of its sound, and how long a socket takes to open.
    gnani_lead_in_s: float = 0.0
    gnani_open_wait_s: float = 0.0
    #: What it was asked, which would-be second request came before `complete`, and its sockets.
    gnani_asked: list[dict[str, Any]] = field(default_factory=list)
    gnani_asked_at: list[float] = field(default_factory=list)
    gnani_overlaps: int = 0
    gnani_sockets: int = 0
    gnani_opened_at: list[float] = field(default_factory=list)
    #: A Sarvam voice socket opened again (after the caller cut in) is taken only after this.
    speech_reopen_wait_s: float = 0.0
    #: The first socket of each is taken only after this.
    hearing_open_wait_s: float = 0.0
    speech_open_wait_s: float = 0.0
    studio_open_wait_s: float = 0.0
    #: From a voice being sent words to its first sound.
    voice_wait_s: float = 0.0

    opened: list[dict[str, Any]] = field(default_factory=list)
    reports: list[dict[str, Any]] = field(default_factory=list)
    report_failures: int = 0
    #: How long our API takes to open it, what it was told meanwhile, and when the loop said it was
    #: leaving.
    open_wait_s: float = 0.0
    so_far: list[dict[str, Any]] = field(default_factory=list)
    left: list[float] = field(default_factory=list)
    #: How often the loop said it could not begin the call.
    unbegun: int = 0
    asked: list[dict[str, Any]] = field(default_factory=list)
    #: Why the model refused a request outright, which Google does for one fault in it.
    refused: list[str] = field(default_factory=list)
    #: The HTTP statuses the next requests of a model are failed with, by model.
    model_fails: dict[str, list[int]] = field(default_factory=dict)
    #: The session asks the model twice where it is slow, so a request dropped is no early answer.
    asked_beside: bool = False
    #: The last answer, when it called a tool.
    acted: Reply | None = None
    tools: list[tuple[str, dict[str, Any], dict[str, str]]] = field(default_factory=list)
    handed_over: int = 0
    spoken: list[str] = field(default_factory=list)
    spoken_http: list[str] = field(default_factory=list)
    speech_config: dict[str, Any] = field(default_factory=dict)
    hearing_query: dict[str, str] = field(default_factory=dict)
    hearing_sockets: int = 0
    #: When the hearing first had two words of what is being said, which is when it may cut in.
    two_words_at: float = 0.0
    speech_sockets: int = 0
    cancelled: list[str] = field(default_factory=list)
    recording: bytes = b""
    recording_type: str = ""


class World:
    def __init__(self) -> None:
        self.calls: dict[str, CallWorld] = {}
        #: Answers a call nobody scripted, for the load test.
        self.default_reply: Reply | None = None
        self.default_words = ""
        self.sse_chunks = 0
        #: The call whose session the delay measure is given, and what it asked for.
        self.measured: str | None = None
        self.measure_asked: list[dict[str, Any]] = []
        self.counted: list[str] = []
        #: What the loop's own server said of itself (`scripts/deploy/voice-server-report.sh`).
        self.server_reports: list[dict[str, Any]] = []
        #: Gnani's limit is the account's, over every call.
        self.gnani_open = 0
        self.gnani_limit = 20

    def by_key(self, key: str) -> CallWorld:
        return self.calls[key.removeprefix("key-")]


#: Each voice has its own pitch, so a test can tell from the sound who spoke.
SARVAM_HERTZ = 500
GNANI_HERTZ = 1000


def _said(text: str, hertz: int = SARVAM_HERTZ) -> bytes:
    return tone(max(0.1, len(text) / VOICE_CHARS_PER_S), hertz=hertz)


_FUNCTION_NAME = re.compile(r"[A-Za-z0-9_:.-]{1,128}")
#: The fields of Google's `Schema` (aistudio.google.com/api-reference/caching, read 19 Dec 2026).
_SCHEMA_FIELDS = frozenset(
    {"type", "format", "title", "description", "nullable", "enum", "items", "properties"}
    | {"maxItems", "minItems", "required", "minProperties", "maxProperties", "minLength"}
    | {"maxLength", "pattern", "example", "anyOf", "propertyOrdering", "default"}
    | {"minimum", "maximum"}
)
#: Models that take no request ending in the model's own turn ("API requests ending with a non-empty
#: model role turn are disallowed", aistudio.google.com/docs/whats-new-gemini-3.6).
_NO_MODEL_TURN_LAST = ("gemini-3.5-", "gemini-3.6-", "gemini-3.7-", "gemini-3.8-", "gemini-4-")


def _refusal(code: int, message: str, status: str) -> JSONResponse:
    error = {"error": {"code": code, "message": message, "status": status}}
    return JSONResponse(error, status_code=code)


def _schema_fault(schema: dict[str, Any], where: str) -> str | None:
    if unknown := set(schema) - _SCHEMA_FIELDS:
        return f"Unknown name \"{sorted(unknown)[0]}\" at '{where}': Cannot find field."
    inner = schema.get("properties") or {}
    if str(schema.get("type", "")).upper() == "OBJECT" and not inner:
        return f"{where}.properties: should be non-empty for OBJECT type"
    if missing := [name for name in schema.get("required") or () if name not in inner]:
        return f"{where}.required: property is not defined: {missing[0]}"
    if any(not isinstance(value, str) for value in schema.get("enum") or ()):
        return f"{where}.enum: only strings are taken"
    for name, each in inner.items():
        if (found := _schema_fault(each, f"{where}.properties[{name}]")) is not None:
            return found
    return None


def refused_by_google(model: str, body: dict[str, Any]) -> str | None:
    """Why Google would refuse this request outright, or None. It validates the whole request before
    running any of it, and our loop takes a refusal for the end of the call.

    Each rule is one Google states or developers were refused by: an OBJECT with no properties
    (github.com/GreenArrow-7/Master-Suit/pull/248; discuss.ai.google.dev/t/56501), a function's name
    and the fields of a schema (aistudio.google.com/api-reference/caching), an action called after
    the model's own turn and an answer anywhere but after its call (discuss.ai.google.dev/t/46213,
    /t/184406), and a model's turn at the end."""
    names: list[str] = []
    for tool in body.get("tools") or ():
        for at, declared in enumerate(
            tool.get("functionDeclarations") or tool.get("function_declarations") or ()
        ):
            names.append(declared["name"])
            if not _FUNCTION_NAME.fullmatch(declared["name"]) or not declared.get("description"):
                return f"function_declarations[{at}]: invalid name or description"
            where = f"function_declarations[{at}].parameters"
            if "parameters" in declared and (fault := _schema_fault(declared["parameters"], where)):
                return fault
    if len(set(names)) != len(names):
        return "Duplicate function declaration found"
    before: dict[str, Any] = {"role": "user", "parts": []}
    for content in body["contents"]:
        parts = content.get("parts") or []
        calls = sum("functionCall" in part for part in parts)
        answers = sum("functionResponse" in part for part in parts)
        if not parts:
            return "contents.parts must not be empty."
        if calls and before["role"] == "model":
            return (
                "Please ensure that function call turn comes immediately after a user turn or "
                "after a function response turn."
            )
        called = sum("functionCall" in part for part in before["parts"])
        if answers != called:
            return (
                "Please ensure that function response turn comes immediately after a function call "
                "turn, and that the number of parts is the same."
            )
        before = content
    if before["role"] == "model" and model.startswith(_NO_MODEL_TURN_LAST):
        return "Requests ending with a model turn are not supported."
    return None


def build(world: World) -> FastAPI:
    app = FastAPI()

    # -- our API -------------------------------------------------------------------------------

    @app.get("/v1/worker/voice")
    async def standing(request: Request) -> Response:
        ours = request.headers.get("authorization") == f"Bearer {'t' * 32}"
        return Response(status_code=200 if ours else 401)

    @app.post("/v1/worker/voice/open")
    async def open_session(request: Request) -> Response:
        if request.headers.get("authorization") != f"Bearer {'t' * 32}":
            return JSONResponse({"title": "no"}, status_code=401)
        body = await request.json()
        call = world.calls.get(body["claim"] or body["carrier_call_id"])
        if call is None or (body["claim"] and body["signature"] != "signed"):
            return JSONResponse({"refused": True, "reason": "claim_not_ours"})
        call.opened.append(body)
        await asyncio.sleep(call.open_wait_s)
        return JSONResponse(call.session)

    @app.post("/v1/worker/voice/server")
    async def server(request: Request) -> Response:
        if request.headers.get("authorization") != f"Bearer {'t' * 32}":
            return JSONResponse({"title": "no"}, status_code=401)
        world.server_reports.append(await request.json())
        return JSONResponse({"status": "kept"})

    @app.post("/v1/worker/voice/measure")
    async def measure_session(request: Request) -> Response:
        if request.headers.get("authorization") != f"Bearer {'t' * 32}":
            return JSONResponse({"title": "no"}, status_code=401)
        world.measure_asked.append(await request.json())
        if world.measured is None:
            return JSONResponse(
                {"detail": "The delay measure is switched off.", "remediation": "Switch it on."},
                status_code=403,
            )
        return JSONResponse(world.calls[world.measured].session)

    @app.post("/v1/worker/voice/{ref}/leaving")
    async def leaving(ref: str, part: int) -> Response:
        call = next(c for c in world.calls.values() if c.session.get("engine_call_id") == ref)
        assert part == call.session.get("part", 0)
        call.left.append(time.monotonic())
        return JSONResponse({"status": "ok"})

    @app.post("/v1/worker/voice/{ref}/cannot-begin")
    async def cannot_begin(ref: str, part: int) -> Response:
        call = next(c for c in world.calls.values() if c.session.get("engine_call_id") == ref)
        assert part == call.session.get("part", 0)
        call.unbegun += 1
        return JSONResponse({"status": "ok"})

    @app.post("/v1/worker/voice/{ref}/so-far")
    async def so_far(ref: str, request: Request) -> Response:
        call = next(c for c in world.calls.values() if c.session.get("engine_call_id") == ref)
        call.so_far.append(await request.json())
        return JSONResponse({"status": "kept"})

    @app.post("/v1/worker/voice/{ref}/end")
    async def end(ref: str, request: Request) -> Response:
        call = next(c for c in world.calls.values() if c.session.get("engine_call_id") == ref)
        if call.report_failures:
            call.report_failures -= 1
            return JSONResponse({"title": "later"}, status_code=503)
        call.reports.append(await request.json())
        return JSONResponse({"status": "recorded"})

    @app.post("/v1/worker/voice/{ref}/hand-over")
    async def hand_over(ref: str, request: Request) -> Response:
        call = next(c for c in world.calls.values() if c.session.get("engine_call_id") == ref)
        call.handed_over += 1
        call.hand_over_asks.append(await request.json())
        await asyncio.sleep(call.hand_over_wait_s)
        connecting = call.hand_over_status == 200
        answer = {
            "status": "connecting" if connecting else "unavailable",
            "say": NOBODY_FREE,
            "close": call.hand_over_closes,
        }
        return JSONResponse(answer, status_code=call.hand_over_status)

    @app.post("/tools/{key}/{name}")
    async def tool(key: str, name: str, request: Request) -> Response:
        call = world.calls[key]
        call.tools.append((name, await request.json(), dict(request.headers)))
        await asyncio.sleep(call.tool_wait_s)
        answer = call.tool_answers.get(name, {"status": "ok", "say": "Done."})
        if isinstance(answer, int):
            return JSONResponse({}, status_code=answer)
        return JSONResponse(answer)

    @app.put("/recordings/{key}")
    async def recording(key: str, request: Request) -> Response:
        world.calls[key].recording = await request.body()
        world.calls[key].recording_type = request.headers.get("content-type", "")
        return Response(status_code=200)

    @app.get("/recordings/{key}")
    async def recording_so_far(key: str) -> Response:
        held = world.calls[key].recording
        return Response(held, status_code=200 if held else 404, media_type="audio/wav")

    # -- Gemini --------------------------------------------------------------------------------

    @app.post("/v1beta/models/{model}:streamGenerateContent")
    async def generate(model: str, request: Request) -> Response:
        call = world.by_key(request.headers["x-goog-api-key"])
        body = await request.json()
        if (wrong := refused_by_google(model, body)) is not None:
            call.refused.append(wrong)
            return _refusal(400, wrong, "INVALID_ARGUMENT")
        if call.model_fails.get(model):
            status = call.model_fails[model].pop(0)
            call.asked.append({"model": model, **body})
            return _refusal(status, "no", "UNAVAILABLE")
        before = call.asked[-1]["contents"] if call.asked else None
        call.asked.append({"model": model, **body})
        if call.acted is not None and before == body["contents"]:
            # Asked early, it wanted a tool, which waits for the turn to be over: the same question
            # is asked again and has the same answer.
            reply = call.acted
        elif call.replies:
            reply = call.replies.popleft()
        else:
            reply = world.default_reply or Reply(["Okay."])
        call.acted = reply if reply.calls else None
        asked_at = time.monotonic()
        if reply.status != 200:
            return _refusal(reply.status, "no", "UNAVAILABLE")

        def event(parts: list[dict[str, Any]], *, last: bool = False) -> str:
            world.sse_chunks += 1
            candidate: dict[str, Any] = {"content": {"role": "model", "parts": parts}, "index": 0}
            if last:
                candidate["finishReason"] = "STOP"
            usage = {
                "promptTokenCount": 1000,
                "cachedContentTokenCount": 600,
                "candidatesTokenCount": 10 * len(reply.pieces),
                "totalTokenCount": 1000 + 10 * len(reply.pieces),
            }
            return f"data: {json.dumps({'candidates': [candidate], 'usageMetadata': usage})}\n\n"

        async def stream() -> AsyncIterator[str]:
            try:
                await asyncio.sleep(reply.wait_s)
            except asyncio.CancelledError:
                # Asked early and thrown away before a word: it is the answer to the next question.
                # Given up for being late, or for a quicker one asked beside it, it is not.
                if time.monotonic() - asked_at < _GIVEN_UP_S and not call.asked_beside:
                    call.replies.appendleft(reply)
                raise
            for piece in reply.pieces:
                yield event([{"text": piece}])
                await asyncio.sleep(reply.gap_s)
            calls = [{"functionCall": {"name": n, "args": a}} for n, a in reply.calls]
            yield event(calls or [{"text": ""}], last=True)

        return StreamingResponse(stream(), media_type="text/event-stream")

    @app.post("/v1beta/models/{model}:countTokens")
    async def count_tokens(model: str, request: Request) -> Response:
        body = await request.json()
        text = body["contents"][0]["parts"][0]["text"]
        world.counted.append(text)
        return JSONResponse({"totalTokens": len(text.split())})

    @app.post("/v1beta/models/{model}:generateContent")
    async def one_answer(model: str, request: Request) -> Response:
        """The two things asked outside a reply: whether the caller has finished, and whether a
        call we placed reached a mailbox, which asks for JSON."""
        call = world.by_key(request.headers["x-goog-api-key"])
        body = await request.json()
        if "responseJsonSchema" in body.get("generationConfig", {}):
            call.machine_asked.append(body)
            said = call.machine.popleft() if call.machine else "conversation"
            other = "voicemail" if said == "conversation" else "conversation"
            answer = {"voicemail": {"choice": said, "probabilities": {said: 0.9, other: 0.1}}}
            part = {"content": {"role": "model", "parts": [{"text": json.dumps(answer)}]}}
            usage = {"promptTokenCount": 300, "candidatesTokenCount": 20, "totalTokenCount": 320}
            return JSONResponse({"candidates": [part], "usageMetadata": usage})
        call.checked.append(body["contents"][0]["parts"][0]["text"])
        await asyncio.sleep(call.finished_wait_s)
        said = call.finished.popleft() if call.finished else "FINISHED"
        part = {"content": {"role": "model", "parts": [{"text": said}]}, "index": 0}
        usage = {"promptTokenCount": 120, "candidatesTokenCount": 2, "totalTokenCount": 122}
        return JSONResponse({"candidates": [part], "usageMetadata": usage})

    # -- Sarvam hearing ------------------------------------------------------------------------

    @app.websocket("/hearing")
    async def hearing(ws: WebSocket) -> None:
        call = world.by_key(ws.headers["api-subscription-key"])
        call.hearing_query = dict(ws.query_params)
        if call.refuse_hearing:
            await ws.close()
            return
        if not call.hearing_sockets:
            await asyncio.sleep(call.hearing_open_wait_s)
        await ws.accept()
        call.hearing_sockets += 1
        await ws.send_json({"event": "session.begin", "request_id": f"r{call.hearing_sockets}"})
        quiet_ms = float(ws.query_params["silence_duration_ms"])
        speaking, quiet, partial_at = False, 0.0, 0.0
        heard_ms, words = 0.0, ""

        async def partial(said: list[str]) -> None:
            if len(said) >= 2 and not call.two_words_at:
                call.two_words_at = time.monotonic()
            await ws.send_json({"event": "transcript.partial", "text": " ".join(said)})

        try:
            while True:
                message = await ws.receive_json()
                if message["event"] == "end":
                    await ws.send_json({"event": "session.end"})
                    await ws.close()
                    return
                if message["event"] != "audio_input":
                    continue
                pcm = base64.b64decode(message["audio"])
                span = len(pcm) / (RATE * 2) * 1000
                if loud(pcm):
                    quiet = 0.0
                    heard_ms += span
                    if not speaking:
                        speaking, heard_ms = True, span
                        words = call.words.popleft() if call.words else world.default_words
                        partial_at = 150.0
                        await ws.send_json({"event": "vad.speech_start"})
                        if call.drop_hearing:
                            call.drop_hearing -= 1
                            await ws.close(code=1011)
                            return
                    if words and heard_ms >= partial_at:
                        partial_at += 300.0
                        said = words.split()
                        await partial(said[: max(1, min(len(said), int(heard_ms / 250)))])
                elif speaking:
                    if not quiet and words:
                        await partial((call.partial_words or words).split())
                    quiet += span
                    if quiet >= quiet_ms and not call.noisy:
                        speaking = False
                        await ws.send_json({"event": "vad.speech_end"})
                        if call.late_words:
                            await partial(call.late_words.split())
                        await asyncio.sleep(call.final_wait_s)
                        final = {"event": "transcript.final", "text": words}
                        if ws.query_params["language_code"] == "auto":
                            found = call.heard_in.popleft() if call.heard_in else "te-IN"
                            final |= {"language": found, "language_confidence": 0.5}
                        await ws.send_json(final)
        except (WebSocketDisconnect, RuntimeError, KeyError):
            return

    @app.post("/hearing-http")
    async def hearing_http(request: Request) -> Response:
        call = world.by_key(request.headers["api-subscription-key"])
        form = form_parts(request.headers["content-type"], await request.body())
        with wave.open(io.BytesIO(form["file"]), "rb") as held:
            seconds, rate = held.getnframes() / held.getframerate(), held.getframerate()
        told = {name: form[name].decode() for name in ("model", "mode", "language_code")}
        call.sent_again.append({**told, "seconds": seconds, "rate": rate})
        await asyncio.sleep(call.heard_again_wait_s)
        if call.heard_again_status != 200:
            return Response(status_code=call.heard_again_status)
        return JSONResponse(
            {"transcript": call.heard_again, "language_code": told["language_code"]}
        )

    # -- Sarvam speech -------------------------------------------------------------------------

    @app.websocket("/sarvam-speech")
    async def sarvam_speech(ws: WebSocket) -> None:
        call = world.by_key(ws.headers["api-subscription-key"])
        if call.refuse_speech:
            await ws.close()
            return
        if call.speech_sockets and call.speech_reopen_wait_s:
            await asyncio.sleep(call.speech_reopen_wait_s)
        elif not call.speech_sockets:
            await asyncio.sleep(call.speech_open_wait_s)
        await ws.accept()
        call.speech_sockets += 1
        pending = ""
        try:
            while True:
                message = await ws.receive_json()
                kind = message["type"]
                if kind == "config":
                    call.speech_config = message["data"]
                elif kind == "text":
                    pending += message["data"]["text"]
                    if len(pending) < call.speech_config["min_buffer_size"]:
                        continue
                elif kind != "flush":
                    continue
                if pending:
                    call.spoken.append(pending)
                    if call.drop_speech:
                        call.drop_speech -= 1
                        await ws.close(code=1011)
                        return
                    if call.silent_speech:
                        call.silent_speech -= 1
                        pending = ""
                        continue
                    sound, pending = _said(pending), ""
                    await asyncio.sleep(call.voice_wait_s)
                    for at in range(0, len(sound), RATE // 5 * 2):
                        piece = base64.b64encode(sound[at : at + RATE // 5 * 2]).decode()
                        data = {"audio": piece, "content_type": "audio/pcm"}
                        await ws.send_json({"type": "audio", "data": data})
                        await asyncio.sleep(_PIECE_S)
                if kind == "flush":
                    await ws.send_json({"type": "event", "data": {"event_type": "final"}})
        except (WebSocketDisconnect, RuntimeError):
            return

    @app.post("/sarvam-speech-http")
    async def sarvam_http(request: Request) -> Response:
        call = world.by_key(request.headers["api-subscription-key"])
        body = await request.json()
        if call.refuse_speech_http:
            return JSONResponse({}, status_code=503)
        call.spoken_http.append(body["text"])
        return JSONResponse({"audios": [base64.b64encode(_said(body["text"])).decode()]})

    # -- Gnani (docs.gnani.ai `api/TTS/tts-websocket`, read 19 Dec 2026) -----------------------

    @app.websocket("/gnani-speech")
    async def gnani_speech(ws: WebSocket) -> None:
        call = world.by_key(ws.headers["x-api-key-id"])
        call.gnani_sockets += 1
        await asyncio.sleep(call.gnani_open_wait_s)
        status = call.gnani_refuses.popleft() if call.gnani_refuses else 0
        if not status and world.gnani_open >= world.gnani_limit:
            status = 429
        if status:
            code = "INVALID_API_KEY" if status == 401 else "RATE_LIMITED"
            body = {"detail": {"error_code": code, "message": "no", "status_code": status}}
            await ws.send_denial_response(JSONResponse(body, status_code=status))
            return
        await ws.accept()
        world.gnani_open += 1
        call.gnani_opened_at.append(time.monotonic())
        speaking: asyncio.Task[None] | None = None

        async def speak(text: str) -> None:
            wait = call.gnani_waits.popleft() if call.gnani_waits else 0.0
            drop = call.gnani_drops.popleft() if call.gnani_drops else None
            await ws.send_json({"type": "start", "message": "Streaming started"})
            if call.gnani_errors:
                call.gnani_errors -= 1
                await ws.send_json({"type": "error", "message": "technical difficulties"})
                return
            await asyncio.sleep(3600 if wait is None else wait)
            sound = bytes(int(call.gnani_lead_in_s * RATE) * 2) + _said(text, GNANI_HERTZ)
            # An odd number of bytes: nothing promises whole samples.
            step, sent = RATE // 5 * 2 - 1, 0
            for number, at in enumerate(range(0, len(sound), step), 1):
                piece = sound[at : at + step]
                data = {"chunk_index": number, "audio": base64.b64encode(piece).decode()}
                await ws.send_json({"type": "audio", "data": {**data, "is_final": False}})
                sent += len(piece)
                if drop is not None and sent >= drop * RATE * 2:
                    await ws.close(code=1011)
                    return
                await asyncio.sleep(_PIECE_S)
            done = {"chunk_index": 0, "audio": "", "is_final": True}
            await ws.send_json({"type": "complete", "data": done})

        try:
            while True:
                message = await ws.receive_json()
                if speaking is not None and not speaking.done():
                    call.gnani_overlaps += 1
                call.gnani_asked.append(message)
                call.gnani_asked_at.append(time.monotonic())
                speaking = asyncio.create_task(speak(message["text"]))
        except (WebSocketDisconnect, RuntimeError):
            return
        finally:
            world.gnani_open -= 1
            if speaking is not None:
                speaking.cancel()

    @app.post("/gnani-speech-http")
    async def gnani_http(request: Request) -> Response:
        call = world.by_key(request.headers["x-api-key-id"])
        body = await request.json()
        if call.refuse_speech_http:
            return JSONResponse({"success": False, "message": "no"}, status_code=500)
        call.spoken_http.append(body["text"])
        return Response(_said(body["text"], GNANI_HERTZ), media_type="application/octet-stream")

    # -- Cartesia ------------------------------------------------------------------------------

    @app.websocket("/cartesia-speech")
    async def cartesia_speech(ws: WebSocket) -> None:
        call = world.by_key(ws.headers["x-api-key"])
        if call.refuse_speech or call.refuse_studio:
            await ws.close()
            return
        await asyncio.sleep(call.studio_open_wait_s)
        await ws.accept()
        call.speech_sockets += 1
        stopped: set[str] = set()
        work: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        tasks: set[asyncio.Task[None]] = set()

        async def speak(key: str, text: str, last: bool) -> None:
            async with work[key]:
                if text.strip():
                    sound = _said(text)
                    await asyncio.sleep(call.voice_wait_s)
                    for at in range(0, len(sound), RATE // 5 * 2):
                        if key in stopped:
                            return
                        piece = base64.b64encode(sound[at : at + RATE // 5 * 2]).decode()
                        await ws.send_json({"type": "chunk", "context_id": key, "data": piece})
                        await asyncio.sleep(_PIECE_S)
                if last and key not in stopped:
                    await ws.send_json({"type": "done", "context_id": key, "done": True})

        try:
            while True:
                message = await ws.receive_json()
                key = message["context_id"]
                if message.get("cancel"):
                    stopped.add(key)
                    call.cancelled.append(key)
                    continue
                text = message.get("transcript", "")
                if text:
                    call.speech_config = message
                    call.spoken.append(text)
                    if call.silent_speech:
                        call.silent_speech -= 1
                        stopped.add(key)
                        error = {"type": "error", "context_id": key, "error": "bad voice"}
                        await ws.send_json(error)
                        continue
                task = asyncio.create_task(speak(key, text, not message["continue"]))
                tasks.add(task)
                task.add_done_callback(tasks.discard)
        except (WebSocketDisconnect, RuntimeError):
            return

    @app.post("/cartesia-speech-http")
    async def cartesia_http(request: Request) -> Response:
        call = world.by_key(request.headers["x-api-key"])
        body = await request.json()
        if call.refuse_speech_http:
            return JSONResponse({}, status_code=503)
        call.spoken_http.append(body["transcript"])
        return Response(_said(body["transcript"]), media_type="audio/pcm")

    # -- the load test's own controls ----------------------------------------------------------

    @app.post("/control/calls")
    async def add_calls(request: Request) -> dict[str, int]:
        body = await request.json()
        world.default_words = body["words"]
        world.default_reply = Reply(**body["reply"])
        for key, session in body["sessions"].items():
            world.calls[key] = CallWorld(session=session)
        return {"calls": len(world.calls)}

    @app.get("/control/server")
    async def all_reports() -> list[dict[str, Any]]:
        return world.server_reports

    @app.get("/control/calls")
    async def all_calls() -> dict[str, Any]:
        return {
            key: {"reports": call.reports, "opened": len(call.opened)}
            for key, call in world.calls.items()
        }

    return app


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(build(World()), host="0.0.0.0", port=int(sys.argv[1]), log_level="warning")
