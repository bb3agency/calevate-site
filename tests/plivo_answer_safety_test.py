"""What keeps a Plivo caller safe when our own answer goes wrong: the application's fallback
answer, the stream's own status reports, Plivo's word on a business application, and the order a
caller is moved off our stream to a person."""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator, Callable
from typing import Any
from urllib.parse import parse_qs, urlsplit
from xml.etree import ElementTree

import carrier_routes
import httpx
import pytest
from apps.api.core.alerting import alert_scope
from apps.api.core.errors import ProblemError
from apps.api.core.settings import get_settings
from apps.api.engine import number_papers
from apps.api.engine.carriers import PlivoCarrier
from apps.api.reliability.call_claims import CARRIER_PATH
from apps.api.reliability.engine_intake_keys import engine_callback_secret
from calevate_shared import voice_lines
from main import app as voice_app
from redis.exceptions import ConnectionError as RedisConnectionError
from tests.own_loop_fakes import (
    LOOP_SETTINGS,
    plivo_headers,
    plivo_holds_the_test_token,
    sign_as_plivo,
)

OURS, CALLER, STAFF = "+918040000001", "+919876500011", "+919876500099"
REF = f"pipecat:{uuid.uuid4()}:{uuid.uuid4()}"


@pytest.fixture(autouse=True)
def _deployment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in LOOP_SETTINGS.items():
        monkeypatch.setattr(get_settings(), name, value)
    monkeypatch.setattr(carrier_routes, "plivo_tokens", plivo_holds_the_test_token)


@pytest.fixture
async def hooks() -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=voice_app),
        base_url="http://hooks",
        event_hooks={"request": [sign_as_plivo]},
    ) as client:
        yield client


def _at(path: str, **query: str) -> str:
    key = {"callback_key": engine_callback_secret("pipecat"), **query}
    return f"{CARRIER_PATH}/{path}?{httpx.QueryParams(key)}"


Answer = Callable[[httpx.Request], httpx.Response]


def _client(answer: Answer, sent: list[httpx.Request]) -> httpx.AsyncClient:
    def handle(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return answer(request)

    return httpx.AsyncClient(transport=httpx.MockTransport(handle), base_url="https://carrier.test")


def _phone(found: str | None) -> Callable[..., Any]:
    async def phone_for(*, caller: str, number: str) -> str | None:
        return found

    return phone_for


TROUBLE = voice_lines.shipped("trouble")[voice_lines.ENGLISH]


# --- the application's fallback answer ----------------------------------------------------------


async def test_the_application_is_made_with_a_fallback_and_an_old_one_is_repaired() -> None:
    sent: list[httpx.Request] = []
    old = {"app_name": "calevate-calls", "app_id": "77", "answer_url": "https://old"}
    rows: list[dict[str, Any]] = [old]

    def answer(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json={"objects": rows})
        return httpx.Response(200, json={"app_id": "78"})

    plivo = PlivoCarrier(_client(answer, sent))
    assert await plivo._application() == "77"
    repaired = json.loads(sent[-1].content)
    assert sent[-1].url.path.endswith("/Application/77/")
    fallback = urlsplit(repaired["fallback_answer_url"])
    assert fallback.path == f"{CARRIER_PATH}/plivo/answer-fallback"
    assert parse_qs(fallback.query)["callback_key"] == [engine_callback_secret("pipecat")]
    assert repaired["fallback_method"] == "POST"

    # Up to date: read, and nothing written.
    rows[:] = [{**old, **repaired}]
    sent.clear()
    assert await plivo._application() == "77"
    assert [r.method for r in sent] == ["GET"]

    # None there: made with every address.
    rows.clear()
    sent.clear()
    assert await plivo._application() == "78"
    made = json.loads(sent[-1].content)
    assert made["app_name"] == "calevate-calls" and "answer-fallback" in made["fallback_answer_url"]


async def test_a_caller_whose_business_gave_a_phone_is_put_through_by_the_fallback(
    hooks: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(carrier_routes, "phone_for", _phone(STAFF))
    came = {"CallUUID": "c-1", "From": CALLER[1:], "To": OURS[1:], "Direction": "inbound"}
    with alert_scope() as raised:
        answer = await hooks.post(_at("plivo/answer-fallback"), data=came)
    assert answer.status_code == 200
    document = ElementTree.fromstring(answer.text)
    assert [part.tag for part in document] == ["Dial", "Speak", "Hangup"]
    assert document.findtext("Dial/Number") == STAFF[1:]
    assert document.findtext("Speak") == TROUBLE
    assert raised == ["voice_answer_fallback_used"]


async def test_a_fallback_without_a_call_id_puts_the_caller_through_and_notes_nothing(
    hooks: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With no call id there is no call to note the ring against; the caller still reaches
    the business's phone."""
    noted: list[str] = []

    async def note(call_id: str) -> None:
        noted.append(call_id)

    monkeypatch.setattr(carrier_routes, "phone_for", _phone(STAFF))
    monkeypatch.setattr(carrier_routes, "note_phone_rung", note)
    came = {"From": CALLER[1:], "To": OURS[1:], "Direction": "inbound"}
    with alert_scope():
        answer = await hooks.post(_at("plivo/answer-fallback"), data=came)
    document = ElementTree.fromstring(answer.text)
    assert document.findtext("Dial/Number") == STAFF[1:]
    assert noted == []


@pytest.mark.parametrize("direction", ["inbound", "outbound"])
async def test_anybody_else_hears_the_trouble_line_and_the_call_ends(
    hooks: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, direction: str
) -> None:
    """Somebody we rang is nobody's caller: the business's phone is for its own callers."""
    found = None if direction == "inbound" else STAFF
    monkeypatch.setattr(carrier_routes, "phone_for", _phone(found))
    came = {"CallUUID": "c-2", "From": CALLER[1:], "To": OURS[1:], "Direction": direction}
    with alert_scope() as raised:
        answer = await hooks.post(_at("plivo/answer-fallback"), data=came)
    document = ElementTree.fromstring(answer.text)
    assert [part.tag for part in document] == ["Speak", "Hangup"]
    assert document.findtext("Speak") == TROUBLE
    assert raised == ["voice_answer_fallback_used"]


async def test_the_fallback_line_is_the_one_in_the_lines_file(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    said = voice_lines.SaidLine("Written elsewhere.", voice_lines.ENGLISH, "written")
    monkeypatch.setattr(carrier_routes.voice_lines, "said", lambda key, language: said)
    assert carrier_routes._trouble_line() == "Written elsewhere."


async def test_the_fallback_answers_nobody_without_our_key_and_plivos_signature(
    hooks: httpx.AsyncClient,
) -> None:
    keyless = f"{CARRIER_PATH}/plivo/answer-fallback"
    assert (await hooks.post(keyless, data={"CallUUID": "c-3"})).status_code == 401
    unsigned = httpx.AsyncClient(transport=httpx.ASGITransport(app=voice_app), base_url="http://h")
    async with unsigned:
        refused = await unsigned.post(_at("plivo/answer-fallback"), data={"CallUUID": "c-3"})
    assert refused.status_code == 401


# --- the stream and what it reports ---------------------------------------------------------------


async def test_the_stream_is_mulaw_held_open_and_reports_to_us(hooks: httpx.AsyncClient) -> None:
    form = {"CallUUID": f"c-{uuid.uuid4()}", "From": CALLER[1:], "To": OURS[1:]}
    answer = await hooks.post(_at("plivo/answer"), data=form)
    stream = ElementTree.fromstring(answer.text).find("Stream")
    assert stream is not None
    assert stream.get("contentType") == "audio/x-mulaw;rate=8000"
    assert (stream.get("bidirectional"), stream.get("keepCallAlive")) == ("true", "true")
    status = urlsplit(str(stream.get("statusCallbackUrl")))
    assert status.path == f"{CARRIER_PATH}/plivo/stream-status"
    assert parse_qs(status.query)["callback_key"] == [engine_callback_secret("pipecat")]
    assert stream.get("statusCallbackMethod") == "POST"


def _told(event: str, stream: str, **more: str) -> dict[str, str]:
    return {"CallUUID": "c-9", "StreamID": stream, "Event": event, **more}


@pytest.mark.parametrize(
    ("event", "more", "alarmed"),
    [
        ("failed", {"StatusReason": "connection_failed"}, True),
        ("DroppedStream", {"Error": "connection disconnected with the remote service"}, True),
        ("stopped", {"StatusReason": "completed", "Duration": "300"}, False),
        ("StopStream", {"Error": "connection disconnected"}, True),
        ("started", {}, False),
        ("StartStream", {}, False),
        ("DegradedStream", {}, False),
        ("SomethingNew", {}, False),
        ("", {}, False),
    ],
)
async def test_a_stream_that_failed_is_alarmed_once_and_any_other_word_is_taken(
    hooks: httpx.AsyncClient, event: str, more: dict[str, str], alarmed: bool
) -> None:
    stream = str(uuid.uuid4())
    with alert_scope() as raised:
        for _ in range(2):
            told = await hooks.post(_at("plivo/stream-status"), data=_told(event, stream, **more))
            assert told.status_code == 200
    assert raised == (["voice_stream_failed"] if alarmed else [])


async def test_a_stream_report_sent_as_json_is_checked_against_its_own_fields(
    hooks: httpx.AsyncClient,
) -> None:
    """The stream pages show JSON bodies; the signature over them is read from the same fields."""
    body = {**_told("failed", str(uuid.uuid4())), "Duration": 0}
    path = _at("plivo/stream-status")
    url = get_settings().webhook_base_url.rstrip("/") + path
    signed = plivo_headers(url, params={k: str(v) for k, v in body.items()})
    with alert_scope() as raised:
        told = await hooks.post(path, json=body, headers=signed)
    assert told.status_code == 200 and raised == ["voice_stream_failed"]
    forged = plivo_headers(url, params={"Event": "started"})
    assert (await hooks.post(path, json=body, headers=forged)).status_code == 401


def test_only_a_json_objects_plain_fields_are_signed_fields() -> None:
    assert carrier_routes._json_params(b"[1]") == {}
    assert carrier_routes._json_params(b"{nope") == {}
    assert carrier_routes._json_params(b'{"a": "x", "b": 2, "c": true, "d": {"e": 1}}') == {
        "a": "x",
        "b": "2",
        "c": "true",
    }


async def test_a_stream_failure_is_alarmed_when_it_cannot_be_told_from_a_repeat(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Down:
        async def set(self, *_a: Any, **_kw: Any) -> None:
            raise RedisConnectionError("down")

    monkeypatch.setattr(carrier_routes, "get_redis", lambda: Down())
    assert await carrier_routes._first_word_of("s-1", "failed") is True
    assert await carrier_routes._first_word_of("", "failed") is True


# --- Plivo's word on a business application -------------------------------------------------------


@pytest.fixture
def queued(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, dict[str, Any], str | None]]:
    jobs: list[tuple[str, dict[str, Any], str | None]] = []

    async def enqueue(job: str, payload: dict[str, Any], *, job_id: str | None = None) -> str:
        jobs.append((job, payload, job_id))
        return str(job_id)

    monkeypatch.setattr(carrier_routes, "enqueue", enqueue)
    return jobs


async def test_plivos_word_on_an_application_queues_its_reading(
    hooks: httpx.AsyncClient, queued: list[tuple[str, dict[str, Any], str | None]]
) -> None:
    marker = f"calevate-{uuid.uuid4()}-1"
    told = await hooks.post(_at("plivo/papers", application=marker), data={"status": "accepted"})
    assert told.status_code == 200
    bare = await hooks.post(_at("plivo/papers"), content=b"{}")
    assert bare.status_code == 200
    assert [(job, payload) for job, payload, _id in queued] == [
        ("check_number_application_now", {"application": marker}),
        ("check_number_application_now", {"application": ""}),
    ]
    # Each delivery is its own reading; a repeat of one delivery is not.
    assert queued[0][2] != queued[1][2] and marker in str(queued[0][2])
    assert (await hooks.post(_at("plivo/papers"))).status_code == 200


async def test_a_word_that_cannot_be_queued_waits_for_the_quarter_hour(
    hooks: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def down(*_a: Any, **_kw: Any) -> None:
        raise RedisConnectionError("down")

    monkeypatch.setattr(carrier_routes, "enqueue", down)
    assert (await hooks.post(_at("plivo/papers", application="x"))).status_code == 200


async def test_plivo_is_given_our_address_only_where_it_can_reach_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    told = number_papers._plivo_callback("calevate-x-1")
    assert told["callback_method"] == "POST"
    assert parse_qs(urlsplit(told["callback_url"]).query)["application"] == ["calevate-x-1"]
    assert told["callback_url"].startswith("https://")

    def no_key(*_a: Any, **_kw: Any) -> str:
        raise ProblemError(kind="dependency", code="intake_key_missing", title="x", detail="x")

    monkeypatch.setattr(number_papers, "callback_address", no_key)
    assert number_papers._plivo_callback("calevate-x-1") == {}
    monkeypatch.setattr(get_settings(), "webhook_base_url", "http://localhost:8100")
    assert number_papers._plivo_callback("calevate-x-1") == {}


# --- moving a caller to a person ------------------------------------------------------------------


async def test_the_caller_is_moved_before_the_stream_is_stopped() -> None:
    """Plivo's order with `keepCallAlive`: transfer, then stop the stream. Stopped first, the leg
    would run on to our `<Redirect>` and the call would end."""
    sent: list[httpx.Request] = []
    plivo = PlivoCarrier(_client(lambda request: httpx.Response(202, json={}), sent))
    await plivo.hand_over("c-1", ref=REF, to=STAFF, caller_id=OURS, number=1)
    asked = [(r.method, r.url.path.split("/Account/")[1].split("/", 1)[1]) for r in sent]
    assert asked == [("POST", "Call/c-1/"), ("DELETE", "Call/c-1/Stream/")]
    assert json.loads(sent[0].content)["legs"] == "aleg"


async def test_a_stream_already_gone_or_not_stopped_leaves_the_caller_moved() -> None:
    for stop in (404, 500):
        sent: list[httpx.Request] = []

        def answer(request: httpx.Request, stop: int = stop) -> httpx.Response:
            if request.method == "DELETE":
                return httpx.Response(stop, json={"error": "x"})
            return httpx.Response(202, json={})

        plivo = PlivoCarrier(_client(answer, sent))
        await plivo.hand_over("c-1", ref=REF, to=STAFF, caller_id=OURS, number=1)
        assert [r.method for r in sent][:1] == ["POST"] and sent[-1].method == "DELETE"


async def test_a_transfer_plivo_refused_stops_no_stream() -> None:
    sent: list[httpx.Request] = []
    plivo = PlivoCarrier(_client(lambda request: httpx.Response(400, json={"error": "x"}), sent))
    with pytest.raises(ProblemError):
        await plivo.hand_over("c-1", ref=REF, to=STAFF, caller_id=OURS, number=1)
    assert [r.method for r in sent] == ["POST"]
