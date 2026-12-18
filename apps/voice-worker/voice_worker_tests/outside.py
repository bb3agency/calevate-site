"""Everything outside our own software, for the walk of the running stack
(`scripts/walk_own_loop.py`): the two phone companies with the phones on them, and the providers
of hearing, thinking and speech.

It answers at the companies' own host names, behind a certificate only the walk's containers
trust, so the stack under test runs on its production addresses and no setting exists that could
point a real deployment here. The providers are `doubles`; the phone companies are written from
their pages under `own-loop-findings/2026-12-02/` (`plivo/voice_api_calls.md`,
`plivo/voice_xml_routing.md`, `plivo/numbers_account-phone-numbers.md`,
`exotel/agentstream_connect-voice-ai.md`, `exotel/agentstream_stream-voicebot-applet.md`).

One conversation is scripted at a time (`/control/script`); calls may overlap.

Run alone: `python -m voice_worker_tests.outside 9000`.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import os
import sys
import time
import uuid
import xml.etree.ElementTree as ET
from collections.abc import Awaitable, Callable, Coroutine
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal
from urllib.parse import parse_qs, parse_qsl, unquote, urlsplit, urlunsplit

import httpx
from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from voice_worker_tests.doubles import CallWorld, Reply, World, build
from voice_worker_tests.fake_carrier import FakePhone

#: Each provider's own address, and the double that answers there.
_REAL_PATHS = {
    ("api.sarvam.ai", "/speech-to-text-realtime/ws"): "/hearing",
    ("api.sarvam.ai", "/text-to-speech/ws"): "/sarvam-speech",
    ("api.sarvam.ai", "/text-to-speech"): "/sarvam-speech-http",
    ("api.cartesia.ai", "/tts/websocket"): "/cartesia-speech",
    ("api.cartesia.ai", "/tts/bytes"): "/cartesia-speech-http",
}
#: What Exotel carries of an address's parameters, all together.
_EXOTEL_PARAMETERS_MAX = 256

#: Where a call's audio goes: the address, and the parameters given back in the first message.
Stream = tuple[str, dict[str, str]]


def plivo_signed(url: str, params: dict[str, Any] | None = None) -> dict[str, str]:
    """Plivo's signature over a request it makes: HMAC-SHA256 under the account token of the URL
    with its query sorted by name and, on a POST, every form field sorted by name after it, then a
    dot and the nonce, in Base64 (plivo-python `plivo/utils/signature_v3.py`, read 10 Dec 2026).
    `params` None is a GET or a stream's opening. The token is the walk's own
    (`scripts/walk_own_loop.py`)."""
    token = os.environ.get("PLIVO_AUTH_TOKEN", "")
    parts = urlsplit(url)
    query = parse_qs(parts.query, keep_blank_values=True)
    signed = urlunsplit((parts.scheme, parts.netloc, unquote(parts.path), "", ""))
    pairs = "&".join(f"{name}={query[name][0]}" for name in sorted(query))
    if pairs or params:
        signed += f"?{pairs}"
    if pairs and params:
        signed += "."
    if params:
        signed += "".join(f"{name}{params[name]}" for name in sorted(params))
    nonce = uuid.uuid4().hex
    made = base64.b64encode(
        hmac.new(token.encode(), f"{signed}.{nonce}".encode(), hashlib.sha256).digest()
    ).decode()
    return {
        "X-Plivo-Signature-V3": made,
        "X-Plivo-Signature-Ma-V3": made,
        "X-Plivo-Signature-V3-Nonce": nonce,
    }


class OneAtATime(World):
    """Every call of the deployment presents the same keys, so the script in hand serves them."""

    def __init__(self) -> None:
        super().__init__()
        self.now = CallWorld(session={})

    def by_key(self, key: str) -> CallWorld:
        return self.now


@dataclass
class Person:
    """What happens when a number is rung."""

    answers: Literal["yes", "busy", "no-answer"] = "yes"
    rings_s: float = 0.3
    #: How long they talk when a caller is put through to them.
    talks_s: float = 4.0


@dataclass
class Line:
    """One call, as its phone company holds it."""

    id: str
    carrier: Literal["plivo", "exotel"]
    direction: Literal["inbound", "outbound"]
    person: str
    ours: str
    over_url: str = ""
    status: str = "queued"
    cause: str = ""
    answered: float | None = None
    ended: float | None = None
    phone: FakePhone | None = None
    #: The stream was taken away to put the caller through.
    redirected: bool = False
    #: The person on this phone ended the call.
    hung_up: bool = False
    #: How many times its audio reached a loop.
    streams: int = 0
    #: For how long, all of them together.
    with_agent_s: float = 0.0
    time_limit_s: float = 14_400
    #: The address the phone company asks once the stream has closed.
    then: str = ""
    #: What the person on the line was told without a loop: `busy`, or a sentence.
    heard: list[str] = field(default_factory=list)
    #: Phones rung in our loop's place.
    rung: list[str] = field(default_factory=list)
    callbacks: list[dict[str, Any]] = field(default_factory=list)

    @property
    def seconds(self) -> int:
        if self.answered is None:
            return 0
        return round((self.ended or time.time()) - self.answered)

    def facts(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "carrier": self.carrier,
            "direction": self.direction,
            "person": self.person,
            "ours": self.ours,
            "status": self.status,
            "over": self.ended is not None,
            "cause": self.cause,
            "seconds": self.seconds,
            "time_limit_s": self.time_limit_s,
            "streams": self.streams,
            "with_agent_s": round(self.with_agent_s, 1),
            "heard_s": self.phone.heard_seconds if self.phone else 0.0,
            "heard": self.heard,
            "rung": self.rung,
            "callbacks": self.callbacks,
        }


def _clock(at: float | None) -> str:
    """A callback's time, which states no zone."""
    return "" if at is None else datetime.fromtimestamp(at).strftime("%Y-%m-%d %H:%M:%S")


def _zoned(at: float | None) -> str | None:
    return datetime.fromtimestamp(at).astimezone().isoformat(" ", "seconds") if at else None


async def _form(request: Request) -> dict[str, str]:
    return dict(parse_qsl((await request.body()).decode(), keep_blank_values=True))


def _digits(number: object) -> str:
    return "".join(ch for ch in str(number or "") if ch.isdigit())


class PhoneCompany:
    """Plivo and Exotel: their REST answers, their callbacks and the phones on their lines."""

    def __init__(self) -> None:
        self.lines: dict[str, Line] = {}
        self.people: dict[str, Person] = {}
        self.applications: dict[str, dict[str, Any]] = {}
        #: By digits: the application (Plivo) or flow (Exotel) a number is pointed at.
        self.numbers: dict[str, dict[str, Any]] = {}
        #: Plivo sub-accounts by Auth ID (`account/api/subaccount`): one per client (D-1126).
        self.subaccounts: dict[str, dict[str, Any]] = {}
        #: The addresses typed by hand into Exotel's Voicebot steps and its Connect step. With no
        #: Connect step the flow ends when the stream does.
        self.voicebot_address = ""
        self.connect_address = ""
        self._http = httpx.AsyncClient(timeout=10)
        self._tasks: set[asyncio.Task[None]] = set()

    def start(self, work: Coroutine[Any, Any, None]) -> None:
        task = asyncio.create_task(work)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def person(self, number: str) -> Person:
        return self.people.get(_digits(number), Person())

    async def _tell(self, line: Line, url: str, fields: dict[str, Any]) -> httpx.Response | None:
        """A callback, tried three times as Plivo does, and signed as Plivo signs every request."""
        where = urlsplit(url).path
        for number in range(3):
            try:
                signed = plivo_signed(url, fields) if line.carrier == "plivo" else None
                answered = await self._http.post(url, data=fields, headers=signed)
            except httpx.HTTPError as exc:
                line.callbacks.append({"to": where, "error": type(exc).__name__})
            else:
                said = fields.get("DialAction") or fields.get("DialStatus")
                said = said or fields.get("CallStatus") or fields.get("Status")
                line.callbacks.append({"to": where, "status": answered.status_code, "said": said})
                if answered.status_code < 500:
                    return answered
            await asyncio.sleep(1 + number)
        return None

    # -- a call's life -------------------------------------------------------------------------

    async def place(self, line: Line, answer: Callable[[Line], Awaitable[Stream | None]]) -> None:
        """Ring the person, then do what the call said to do when they pick up."""
        person = self.person(line.person)
        line.status = "ringing"
        await asyncio.sleep(person.rings_s)
        if line.ended is not None:
            return
        if person.answers != "yes":
            cause = "Busy Line" if person.answers == "busy" else "Ring Timeout Reached"
            await self.over(line, person.answers, cause)
            return
        await self.connect(line, answer)

    async def connect(self, line: Line, answer: Callable[[Line], Awaitable[Stream | None]]) -> None:
        line.status, line.answered = "in-progress", line.answered or time.time()
        stream = await answer(line)
        if stream is None:
            await self.over(line, "completed", line.cause or "End Of XML Instructions")
            return
        inbound = line.direction == "inbound"
        phone = FakePhone(
            "",
            line.id,
            carrier=line.carrier,
            url=stream[0],
            call_id=line.id,
            parameters=stream[1],
            caller=line.person if inbound else line.ours,
            called=line.ours if inbound else line.person,
            headers=plivo_signed(stream[0]) if line.carrier == "plivo" else None,
        )
        try:
            await phone.connect()
        except Exception as exc:  # the loop refused the socket, or is not there
            if line.carrier == "exotel" and await self.exotel_connect(line):
                await self.connect(line, self.exotel_flow)
            elif line.then:
                await self.connect(line, self.plivo_answer(line.then))
            else:
                await self.over(line, "completed", f"stream:{type(exc).__name__}")
            return
        line.phone, line.streams, began = phone, line.streams + 1, time.time()
        with suppress(TimeoutError):
            async with asyncio.timeout(line.time_limit_s):
                await phone.closed.wait()
        line.with_agent_s += time.time() - began
        if line.redirected:
            return
        left = line.carrier == "exotel" and line.streams == 1 and not line.hung_up
        if left and await self.exotel_connect(line):
            await self.connect(line, self.exotel_flow)
            return
        if line.then and not line.hung_up and line.ended is None:
            # "Subsequent XML executes only after stream disconnects."
            await self.connect(line, self.plivo_answer(line.then))
            return
        await self.over(line, "completed", line.cause or "Normal Hangup")

    async def over(self, line: Line, status: str, cause: str) -> None:
        if line.ended is not None:
            return
        line.status, line.cause, line.ended = status, cause, time.time()
        if line.phone is not None:
            await line.phone.hang_up()
        if not line.over_url:
            return
        if line.carrier == "plivo":
            fields: dict[str, Any] = {
                **self.plivo_fields(line),
                "CallStatus": status,
                "Duration": str(line.seconds),
                "BillDuration": str(-(-line.seconds // 30) * 30),
                "AnswerTime": _clock(line.answered),
                "EndTime": _clock(line.ended),
                "HangupCauseName": cause,
            }
        else:
            fields = {
                "CallSid": line.id,
                "EventType": "terminal",
                "Status": status,
                "Direction": "outbound-api",
                "From": line.person,
                "To": line.ours,
                "ConversationDuration": str(line.seconds),
            }
        await self._tell(line, line.over_url, fields)

    # -- Plivo ---------------------------------------------------------------------------------

    @staticmethod
    def plivo_fields(line: Line) -> dict[str, Any]:
        inbound = line.direction == "inbound"
        return {
            "CallUUID": line.id,
            "From": _digits(line.person if inbound else line.ours),
            "To": _digits(line.ours if inbound else line.person),
            "Direction": line.direction,
            "CallStatus": line.status,
        }

    def plivo_answer(self, answer_url: str) -> Callable[[Line], Awaitable[Stream | None]]:
        async def ask(line: Line) -> Stream | None:
            said = await self._tell(line, answer_url, self.plivo_fields(line))
            return await self._plivo_does(line, said)

        return ask

    async def _plivo_does(self, line: Line, said: httpx.Response | None) -> Stream | None:
        """What a document says, up to its stream. A caller turned away before anything else was
        done with the call is not picked up for."""
        line.then = ""
        if said is None or not said.is_success:
            return None
        document = ET.fromstring(said.text)
        line.then = document.findtext("Redirect") or ""
        for part in document:
            if part.tag == "Stream" and part.text:
                assert part.get("keepCallAlive") == "true" and part.get("bidirectional") == "true"
                return part.text.strip(), {}
            if part.tag == "Wait":
                await asyncio.sleep(int(part.get("length") or 1))
            elif part.tag == "Dial":
                number = str(part.findtext("Number"))
                line.rung.append(number)
                told = await self._dials(line, part, number)
                # "redirect": false, so the result is told and this document goes on.
                await self._tell(line, str(part.get("action")), told)
                if told["DialStatus"] == "completed":
                    return None
            elif part.tag == "Speak":
                line.heard.append(part.text or "")
            elif part.tag == "Hangup" and part.get("reason") == "busy" and not line.streams:
                line.heard.append("busy")
                line.answered, line.cause = None, "Busy Line"
        return None

    async def put_through(self, line: Line, address: str) -> None:
        """Take the caller off the stream and ring whoever the document names."""
        line.redirected = True
        said = await self._tell(line, address, self.plivo_fields(line))
        if line.phone is not None:
            await line.phone.hang_up()
        dial = ET.fromstring(said.text).find("Dial") if said is not None else None
        number = dial.findtext("Number") if dial is not None else None
        if dial is None or not number:
            await self.over(line, "completed", "End Of XML Instructions")
            return
        result = str(dial.get("action"))
        fields = await self._dials(line, dial, number)

        async def after(line: Line) -> Stream | None:
            return await self._plivo_does(line, await self._tell(line, result, fields))

        # "Redirect to action URL when complete": what it answers is what the call does next.
        line.redirected = False
        await self.connect(line, after)

    async def _dials(self, line: Line, dial: ET.Element, number: str) -> dict[str, Any]:
        """Ring a second phone, tell its callback what it does, and answer with what the Dial's
        `action` is told."""
        person = self.person(number)
        legs = {
            "DialALegUUID": line.id,
            "DialBLegUUID": str(uuid.uuid4()),
            "CallStatus": "in-progress",
        }
        heard = str(dial.get("callbackUrl"))
        await asyncio.sleep(person.rings_s)
        if person.answers == "yes":
            await self._tell(line, heard, {**legs, "DialAction": "answer"})
            await asyncio.sleep(person.talks_s)
            talked = str(round(person.talks_s))
            await self._tell(
                line, heard, {**legs, "DialAction": "hangup", "DialBLegDuration": talked}
            )
        status = "completed" if person.answers == "yes" else person.answers
        return {**legs, "DialStatus": status, "DialRingStatus": "true"}

    # -- Exotel --------------------------------------------------------------------------------

    @staticmethod
    def exotel_stream(address: str) -> Stream:
        """The address as Exotel opens it: its parameters are given back in the first message
        and may be gone from the address itself."""
        parts = urlsplit(address)
        assert len(parts.query) <= _EXOTEL_PARAMETERS_MAX, "Exotel would cut this address off"
        return urlunsplit(parts._replace(query="")), dict(parse_qsl(parts.query))

    async def exotel_flow(self, line: Line) -> Stream | None:
        """The Voicebot step asks our address where the audio goes."""
        asked = await self._http.get(
            httpx.URL(self.voicebot_address).copy_merge_params(
                {"CallSid": line.id, "CallFrom": line.person, "CallTo": line.ours}
            )
        )
        where = urlsplit(self.voicebot_address).path
        line.callbacks.append({"to": where, "status": asked.status_code})
        return self.exotel_stream(asked.json()["url"]) if asked.is_success else None

    async def exotel_connect(self, line: Line) -> bool:
        """The Connect step after the first Voicebot step: ask who to ring, and ring them. True
        when nobody answered, after which the flow has its second Voicebot step."""
        if not self.connect_address:
            return False
        asked = await self._http.get(
            httpx.URL(self.connect_address).copy_merge_params(
                {"CallSid": line.id, "CallFrom": line.person, "CallTo": line.ours}
            )
        )
        where = urlsplit(self.connect_address).path
        line.callbacks.append({"to": where, "status": asked.status_code})
        said = asked.json() if asked.is_success else {}
        numbers = (said.get("destination") or {}).get("numbers") or []
        if not numbers:
            return False
        line.rung.append(_digits(numbers[0]))
        person = self.person(numbers[0])
        await asyncio.sleep(person.rings_s)
        if person.answers == "yes":
            await asyncio.sleep(person.talks_s)
        status = "completed" if person.answers == "yes" else person.answers
        talked = round(person.talks_s) if status == "completed" else 0
        await self._http.get(
            httpx.URL(said["dial_passthru_event_url"]).copy_merge_params(
                {"CallSid": line.id, "DialCallStatus": status, "DialCallDuration": str(talked)}
            )
        )
        return status != "completed"


def _filled(schema: Any, wanted: dict[str, Any], name: str, defs: dict[str, Any]) -> Any:
    """A value the schema accepts: what the walk said for a field of this name, else the emptiest
    one."""
    if "$ref" in schema:
        return _filled(defs[schema["$ref"].rsplit("/", 1)[-1]], wanted, name, defs)
    if name in wanted:
        return wanted[name]
    if choices := schema.get("anyOf"):
        if any(choice.get("type") == "null" for choice in choices):
            return None
        return _filled(choices[0], wanted, name, defs)
    if options := schema.get("enum"):
        return None if None in options else options[0]
    kinds = schema.get("type")
    kinds = kinds if isinstance(kinds, list) else [kinds]
    if "null" in kinds:
        return None
    if "object" in kinds:
        inner = schema.get("properties", {})
        return {key: _filled(value, wanted, key, defs) for key, value in inner.items()}
    empty: dict[Any, Any] = {"array": [], "boolean": False, "integer": 0, "number": 0}
    return empty.get(kinds[0], "")


def _not_found() -> JSONResponse:
    return JSONResponse({"error": "not found"}, status_code=404)


def _serve_models(app: FastAPI, asked: list[dict[str, Any]], fields: dict[str, Any]) -> None:
    """The models asked outside a call: the post-call jobs and the dashboard."""

    async def complete(request: Request) -> Response:
        body = await request.json()
        asked.append(body)
        stated = (body.get("response_format") or {}).get("json_schema") or {}
        schema = stated.get("schema")
        said = _filled(schema, fields, "", schema.get("$defs", {})) if schema else fields
        message = {"role": "assistant", "content": json.dumps(said)}
        return JSONResponse(
            {
                "id": "walk",
                "object": "chat.completion",
                "model": body.get("model"),
                "choices": [{"index": 0, "message": message, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 900, "completion_tokens": 60, "total_tokens": 960},
            }
        )

    app.add_api_route("/v1/chat/completions", complete, methods=["POST"])
    app.add_api_route("/v1beta/openai/chat/completions", complete, methods=["POST"])

    async def listed() -> dict[str, Any]:
        return {"object": "list", "data": []}

    app.add_api_route("/v1/models", listed, methods=["GET"])
    app.add_api_route("/v1beta/openai/models", listed, methods=["GET"])


def _serve_voices(app: FastAPI) -> None:
    @app.get("/voices")
    async def voices(request: Request) -> dict[str, Any]:
        """Cartesia's library: one voice for each language asked for."""
        language = request.query_params.get("language", "en")
        row = {
            "id": f"walk-studio-{language}",
            "name": f"Walk {language}",
            "status": "active",
            "gender": "feminine",
            "accents": [{"locale": f"{language}-IN", "is_native": True}],
        }
        return {"data": [row], "has_more": False}


def _serve_plivo(app: FastAPI, company: PhoneCompany) -> None:
    root = "/v1/Account/{account}"

    @app.get(root + "/")
    async def account(account: str) -> dict[str, str]:
        return {"auth_id": account, "cash_credits": "100000.00"}

    @app.get(root + "/Call/")
    async def calls(request: Request) -> dict[str, Any]:
        """The live and queued lists, which hold ids only. Nothing here asks for past records."""
        asked = request.query_params
        queued = asked.get("status") == "queued"
        found = [
            line.id
            for line in company.lines.values()
            if line.carrier == "plivo"
            and line.ended is None
            and (line.status == "queued") == queued
        ]
        start = int(asked.get("offset", 0))
        return {"api_id": "a", "calls": found[start : start + int(asked.get("limit", 20))]}

    @app.post(root + "/Call/")
    async def dial(request: Request) -> Response:
        body = await request.json()
        line = Line(
            id=str(uuid.uuid4()),
            carrier="plivo",
            direction="outbound",
            person=f"+{body['to']}",
            ours=f"+{body['from']}",
            over_url=body["hangup_url"],
            time_limit_s=float(body["time_limit"]),
        )
        company.lines[line.id] = line
        company.start(company.place(line, company.plivo_answer(body["answer_url"])))
        return JSONResponse(
            {"message": "call fired", "request_uuid": line.id, "api_id": "a"}, status_code=201
        )

    @app.delete(root + "/Call/{call}/")
    async def hang_up(call: str) -> Response:
        line = company.lines.get(call)
        if line is None or line.ended is not None:
            return _not_found()
        company.start(company.over(line, "completed", "API Hangup"))
        return Response(status_code=204)

    @app.delete(root + "/Request/{call}/")
    async def cancel(call: str) -> Response:
        return _not_found()

    @app.post(root + "/Call/{call}/")
    async def transfer(call: str, request: Request) -> Response:
        line, body = company.lines.get(call), await request.json()
        if line is None or line.ended is not None:
            return _not_found()
        company.start(company.put_through(line, body["aleg_url"]))
        return JSONResponse({"message": "call transferred", "call_uuids": [call]}, status_code=202)

    @app.delete(root + "/Call/{call}/Stream/")
    async def stop_streams(call: str) -> Response:
        """Asked once the caller has been moved, which already took the stream away."""
        return Response(status_code=204) if call in company.lines else _not_found()

    @app.get(root + "/Call/{call}/")
    async def one_call(call: str, request: Request) -> Response:
        line, live = company.lines.get(call), request.query_params.get("status") == "live"
        if line is None or live != (line.ended is None):
            return _not_found()
        said = company.plivo_fields(line)
        if live:
            return JSONResponse(
                {
                    "call_uuid": call,
                    "call_status": line.status,
                    "direction": line.direction,
                    "from": said["From"],
                    "to": said["To"],
                }
            )
        return JSONResponse(
            {
                "call_uuid": call,
                "call_direction": line.direction,
                "from_number": said["From"],
                "to_number": said["To"],
                "call_duration": line.seconds,
                "answer_time": _zoned(line.answered),
                "end_time": _zoned(line.ended),
                "hangup_cause_name": line.cause,
            }
        )

    @app.get(root + "/Application/")
    async def applications(request: Request) -> dict[str, Any]:
        name = request.query_params.get("app_name", "")
        owner = request.query_params.get("subaccount")
        return {
            "objects": [
                a
                for a in company.applications.values()
                if a["app_name"] == name and (owner is None or a.get("subaccount") == owner)
            ]
        }

    @app.post(root + "/Application/")
    async def make_application(request: Request) -> Response:
        app_id = str(len(company.applications) + 1001)
        company.applications[app_id] = {"app_id": app_id, **await request.json()}
        return JSONResponse({"app_id": app_id}, status_code=201)

    @app.post(root + "/Application/{app_id}/")
    async def change_application(app_id: str, request: Request) -> Response:
        company.applications[app_id].update(await request.json())
        return JSONResponse({"message": "changed"}, status_code=202)

    @app.get(root + "/Number/")
    async def numbers(request: Request) -> dict[str, Any]:
        owner = request.query_params.get("subaccount")
        rows = [
            {"number": number, "voice_enabled": True, "monthly_rental_rate": "2.50", **held}
            for number, held in company.numbers.items()
            if owner is None or held.get("subaccount") == owner
        ]
        return {"objects": rows, "meta": {"total_count": len(rows)}}

    @app.get(root + "/Number/{number}/")
    async def one_number(number: str) -> Response:
        if number not in company.numbers:
            return _not_found()
        return JSONResponse({"number": number, "subaccount": None, **company.numbers[number]})

    @app.post(root + "/Number/{number}/")
    async def point_number(number: str, request: Request) -> Response:
        if number not in company.numbers:
            return _not_found()
        company.numbers[number]["application"] = (await request.json())["app_id"]
        return JSONResponse({"message": "changed"}, status_code=202)

    @app.get(root + "/Subaccount/")
    async def subaccounts() -> dict[str, Any]:
        rows = list(company.subaccounts.values())
        return {"objects": rows, "meta": {"total_count": len(rows)}}


def _serve_exotel(app: FastAPI, company: PhoneCompany) -> None:
    @app.post("/v1/Accounts/{account}/Calls/connect")
    async def connect(request: Request) -> dict[str, Any]:
        form = await _form(request)
        line = Line(
            id=uuid.uuid4().hex,
            carrier="exotel",
            direction="outbound",
            person=form["From"],
            ours=form["CallerId"],
            over_url=form["StatusCallback"],
            time_limit_s=float(form["TimeLimit"]),
        )
        company.lines[line.id] = line
        assert ("Url" in form) != ("StreamUrl" in form), "a flow or a stream, never both"
        assert "Url" not in form or "StatusCallbackEvents[]" not in form, "Exotel answers 400"

        async def stream(_line: Line) -> Stream:
            return company.exotel_stream(form["StreamUrl"])

        company.start(company.place(line, company.exotel_flow if "Url" in form else stream))
        return {"Call": {"Sid": line.id, "Status": "queued", "Direction": "outbound-api"}}

    @app.get("/v1/Accounts/{account}/Calls/{call}.json")
    async def one_call(call: str) -> Response:
        line = company.lines.get(call)
        if line is None:
            return _not_found()
        row = {
            "Sid": call,
            "Status": line.status,
            "Direction": "inbound" if line.direction == "inbound" else "outbound-api",
            "From": line.person,
            "To": line.ours,
            "Details": {"ConversationDuration": line.seconds},
        }
        return JSONResponse({"Call": row})

    @app.get("/v2_beta/Accounts/{account}/IncomingPhoneNumbers")
    async def numbers() -> dict[str, Any]:
        return {"data": [{"sid": f"sid{n}", "phone_number": f"+{n}"} for n in company.numbers]}

    @app.put("/v2_beta/Accounts/{account}/IncomingPhoneNumbers/{sid}")
    async def point_number(sid: str, request: Request) -> Response:
        form = await _form(request)
        company.numbers[sid.removeprefix("sid")]["flow"] = form.get("VoiceUrl", "")
        return JSONResponse({"sid": sid})


def _serve_controls(app: FastAPI, company: PhoneCompany, world: OneAtATime) -> None:
    @app.post("/control/numbers")
    async def hold(request: Request) -> dict[str, int]:
        for number in (await request.json())["numbers"]:
            company.numbers.setdefault(_digits(number), {"application": None, "flow": ""})
        return {"held": len(company.numbers)}

    @app.post("/control/people")
    async def people(request: Request) -> dict[str, int]:
        for number, how in (await request.json()).items():
            company.people[_digits(number)] = Person(**how)
        return {"known": len(company.people)}

    @app.post("/control/ring")
    async def ring(request: Request) -> Response:
        """Somebody picks up a phone and rings one of our numbers."""
        body = await request.json()
        held = company.numbers[_digits(body["to"])]
        line = Line(
            id=uuid.uuid4().hex if body["carrier"] == "exotel" else str(uuid.uuid4()),
            carrier=body["carrier"],
            direction="inbound",
            person=body["from"],
            ours=body["to"],
        )
        company.lines[line.id] = line
        if line.carrier == "exotel":
            company.voicebot_address = body["address"]
            company.connect_address = body.get("connect", "")
            if not held["flow"]:
                return JSONResponse({"error": "the number is on no flow"}, status_code=409)
            company.start(company.connect(line, company.exotel_flow))
            return JSONResponse(line.facts())
        application = company.applications.get(str(held["application"]))
        if application is None:
            return JSONResponse({"error": "the number is on no application"}, status_code=409)
        line.over_url = application["hangup_url"]
        company.start(company.connect(line, company.plivo_answer(application["answer_url"])))
        return JSONResponse(line.facts())

    @app.get("/control/lines")
    async def lines() -> list[dict[str, Any]]:
        return [line.facts() for line in company.lines.values()]

    async def perform(act: str, phone: FakePhone, line: Line, body: dict[str, Any]) -> None:
        match act:
            case "say":
                # Twice, for a hearing that loses the first try and is asked to hear it again.
                world.now.words.extend([body["text"]] * body.get("heard", 1))
                phone.say(body.get("seconds", 1.0))
            case "speaks":
                await phone.until_agent_speaks(limit_s=body.get("limit_s", 10))
            case "stops":
                await phone.until_agent_stops(
                    quiet_s=body.get("quiet_s", 0.6), limit_s=body.get("limit_s", 25)
                )
            case "closes":
                async with asyncio.timeout(body.get("limit_s", 30)):
                    await phone.closed.wait()
            case "hang-up":
                line.hung_up = True
                await phone.hang_up()
            case _:
                raise AssertionError(f"no such act: {act}")

    @app.post("/control/lines/{call}/{act}")
    async def do(call: str, act: str, request: Request) -> Response:
        line, body = company.lines[call], json.loads(await request.body() or b"{}")
        for _ in range(100):
            if line.phone is not None or line.ended is not None:
                break
            await asyncio.sleep(0.05)
        if line.phone is None:
            return JSONResponse({"error": "no stream", **line.facts()}, status_code=409)
        try:
            await perform(act, line.phone, line, body)
        except (AssertionError, TimeoutError) as exc:
            error = str(exc) or f"{act}: timed out"
            return JSONResponse({"error": error, **line.facts()}, status_code=409)
        return JSONResponse(line.facts())


def build_outside() -> FastAPI:
    world, company = OneAtATime(), PhoneCompany()
    #: Requests no double answers: the walk fails on any.
    strangers: list[str] = []
    asked: list[dict[str, Any]] = []
    fields: dict[str, Any] = {}
    app = build(world)
    _serve_models(app, asked, fields)
    _serve_voices(app)
    _serve_plivo(app, company)
    _serve_exotel(app, company)
    _serve_controls(app, company, world)

    @app.post("/control/script")
    async def script(request: Request) -> dict[str, bool]:
        """What the model answers, what fails, and what the post-call model fills in."""
        body = await request.json()
        fields.clear()
        fields.update(body.pop("fields", {}))
        replies = body.pop("replies", [])
        world.now = CallWorld(session={}, **body)
        world.now.replies.extend(Reply(**r) if isinstance(r, dict) else Reply([r]) for r in replies)
        return {"ok": True}

    @app.get("/control/seen")
    async def seen() -> dict[str, Any]:
        now = world.now
        return {
            "strangers": strangers,
            "asked": now.asked,
            "spoken": now.spoken,
            "spoken_http": now.spoken_http,
            "hearing_query": now.hearing_query,
            "speech_config": now.speech_config,
            "model_jobs": asked,
            "numbers": company.numbers,
            "applications": company.applications,
        }

    @app.api_route("/{path:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH"])
    async def unknown(path: str, request: Request) -> Response:
        strangers.append(f"{request.method} {request.headers.get('host')}/{path}")
        return JSONResponse({"error": "nobody here answers this"}, status_code=404)

    return app


class RealAddresses:
    """Hands a request at a provider's own address to the double behind it."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] in ("http", "websocket"):
            host = dict(scope["headers"]).get(b"host", b"").decode().split(":")[0]
            path = _REAL_PATHS.get((host, scope["path"]))
            if path is not None:
                scope = {**scope, "path": path, "raw_path": path.encode()}
        await self.app(scope, receive, send)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        RealAddresses(build_outside()),
        host="0.0.0.0",
        port=int(sys.argv[1]),
        log_level="warning",
        ws_ping_interval=None,
    )
