"""The phone companies behind our own call loop (D-1097): what we send them, what they ask us
while somebody waits on the line, and what they tell us afterwards."""

from __future__ import annotations

import asyncio
import base64
import dataclasses
import json
import re
import uuid
from collections.abc import AsyncIterator, Callable
from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from urllib.parse import parse_qs, parse_qsl, urlsplit
from xml.etree import ElementTree

import carrier_routes
import httpx
import pytest
import webhook_routes
from apps.api.core.alerting import alert_scope
from apps.api.core.errors import ProblemError
from apps.api.core.fx import usd_inr_rate_now
from apps.api.core.redis import get_redis
from apps.api.core.settings import get_settings
from apps.api.engine.carriers import ExotelCarrier, PlivoCarrier, read_event
from apps.api.reliability.call_claims import (
    CARRIER_PATH,
    hand_over_address,
    plus,
    read_claim,
    waiting_transfer_key,
)
from apps.api.reliability.engine_intake_keys import engine_callback_secret, open_delivery
from calevate_shared.engine import NumberSearch, NumberSpec
from calevate_shared.events import CallStatus
from engine_intake import verify_source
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
EXOTEL = {
    "exotel_account_sid": "calevate1",
    "exotel_api_key": "key",
    "exotel_api_token": "token",
    "exotel_api_host": "api.in.exotel.com",
    "exotel_flow_id": "926",
}


@pytest.fixture(autouse=True)
def _deployment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in {**LOOP_SETTINGS, **EXOTEL}.items():
        monkeypatch.setattr(get_settings(), name, value)
    monkeypatch.setattr(carrier_routes, "plivo_tokens", plivo_holds_the_test_token)


Answer = Callable[[httpx.Request], httpx.Response]


def _client(answer: Answer, sent: list[httpx.Request]) -> httpx.AsyncClient:
    def handle(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return answer(request)

    return httpx.AsyncClient(transport=httpx.MockTransport(handle), base_url="https://carrier.test")


def _always(status: int, body: Any = None) -> Answer:
    return lambda request: httpx.Response(status, json=body if body is not None else {})


def _claim_in(address: str) -> Any:
    query = parse_qs(urlsplit(address).query)
    if "/ws/exotel?" in address:
        return read_claim(*query["c"][0].split("."))
    held = json.loads(base64.urlsafe_b64decode(query["body"][0]))
    return read_claim(held["c"], held["s"])


# --- what we send -----------------------------------------------------------------------------


async def test_a_plivo_dial_names_the_call_and_keeps_every_number_out_of_the_addresses() -> None:
    sent: list[httpx.Request] = []
    plivo = PlivoCarrier(_client(_always(201, {"request_uuid": "r-1"}), sent))
    way: dict[str, Any] = {"to": CALLER, "caller_id": OURS, "ref": REF, "time_limit_s": 660}
    assert await plivo.dial(**way, movable=True) == "r-1"
    asked = json.loads(sent[0].content)
    assert (asked["from"], asked["to"], asked["time_limit"]) == (OURS[1:], CALLER[1:], 660)
    for address in (asked["answer_url"], asked["hangup_url"]):
        query = dict(parse_qsl(urlsplit(address).query))
        assert query["ref"] == REF and query["callback_key"] == engine_callback_secret("pipecat")
        assert CALLER[3:] not in address and OURS[3:] not in address


async def test_an_exotel_dial_goes_straight_to_the_loop_with_the_call_signed() -> None:
    sent: list[httpx.Request] = []
    exotel = ExotelCarrier(_client(_always(200, {"Call": {"Sid": "ex-1"}}), sent))
    way: dict[str, Any] = {"to": CALLER, "caller_id": OURS, "ref": REF, "time_limit_s": 660}
    assert await exotel.dial(**way, movable=False) == "ex-1"
    asked = parse_qs(sent[0].content.decode())
    claim = _claim_in(asked["StreamUrl"][0])
    assert claim.engine_call_id == REF and claim.fresh()
    assert asked["StreamUrl"][0].startswith("wss://loop.example.test/ws/exotel?")
    assert "/exotel/status?" in asked["StatusCallback"][0]


async def test_an_exotel_call_that_may_be_put_through_is_placed_through_the_flow(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Exotel refuses the event list on one, and takes no stream address with it."""
    monkeypatch.setattr(get_settings(), "exotel_flow_id", "4242")
    sent: list[httpx.Request] = []
    exotel = ExotelCarrier(_client(_always(200, {"Call": {"Sid": "ex-1"}}), sent))
    way: dict[str, Any] = {"to": CALLER, "caller_id": OURS, "ref": REF, "time_limit_s": 660}
    assert await exotel.dial(**way, movable=True) == "ex-1"
    asked = parse_qs(sent[0].content.decode())
    assert asked["Url"][0].endswith("/exoml/start_voice/4242")
    assert not {"StreamUrl", "StreamType", "StatusCallbackEvents[]"} & set(asked)
    assert "/exotel/status?" in asked["StatusCallback"][0]


@pytest.mark.parametrize("carrier", [PlivoCarrier, ExotelCarrier])
async def test_a_dial_accepted_without_a_name_is_not_called_placed(carrier: Any) -> None:
    with pytest.raises(ProblemError) as unusable:
        await carrier(_client(_always(200, {}), [])).dial(
            to=CALLER, caller_id=OURS, ref=REF, time_limit_s=60, movable=False
        )
    assert unusable.value.code == "engine_bad_response"


async def test_a_plivo_hang_up_reaches_a_queued_dial_and_never_the_whole_account() -> None:
    sent: list[httpx.Request] = []
    queued = _client(
        lambda r: httpx.Response(404 if "/Call/" in r.url.path else 204, json={}), sent
    )
    assert await PlivoCarrier(queued).hang_up("r-1")
    assert [r.url.path.split("MATEST")[1] for r in sent] == ["/Call/r-1/", "/Request/r-1/"]
    assert not await PlivoCarrier(_client(_always(404), [])).hang_up("r-1")
    with pytest.raises(ValueError, match="by its id"):
        await PlivoCarrier(queued).hang_up("")
    assert len(sent) == 2


async def test_plivo_moves_the_caller_to_a_document_only_we_can_write() -> None:
    sent: list[httpx.Request] = []
    plivo = PlivoCarrier(_client(_always(202), sent))
    await plivo.hand_over("c-1", ref=REF, to=STAFF, caller_id=OURS, number=1)
    asked = json.loads(sent[0].content)
    assert asked["legs"] == "aleg" and STAFF[3:] not in asked["aleg_url"]


@pytest.mark.parametrize(
    ("streams", "live", "left"),
    [
        ([{"end_time": "2026-12-04 10:00:00+05:30"}], True, True),
        ([{"end_time": "2026-12-04 10:00:00+05:30"}], False, False),
        ([{"end_time": "2026-12-04 10:00:00+05:30"}, {"end_time": None}], True, False),
        ([{"stream_id": "s"}], True, False),
        ([], True, False),
    ],
)
async def test_a_caller_off_every_stream_and_still_live_was_moved(
    streams: list[dict[str, Any]], live: bool, left: bool
) -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/Call/c1/Stream/"):
            return httpx.Response(200, json={"objects": streams})
        if live and request.url.params.get("status") == "live":
            return httpx.Response(200, json={"call_uuid": "c1", "call_status": "in-progress"})
        if live:
            return httpx.Response(404, json={})
        return httpx.Response(200, json={"call_uuid": "c1", "call_duration": 5})

    assert await PlivoCarrier(_client(answer, [])).left_our_stream("c1") is left


async def test_plivo_says_how_a_finished_call_went_and_whether_one_is_live() -> None:
    done = {
        "call_uuid": "c-1",
        "call_duration": 75,
        "answer_time": "2026-12-02 10:00:00+05:30",
        "end_time": "2026-12-02 10:01:15+05:30",
        "call_direction": "outbound",
        "to_number": CALLER[1:],
        "hangup_cause_name": "Normal Hangup",
    }
    over = await PlivoCarrier(_client(_always(200, done), [])).call("c-1")
    assert (
        over is not None
        and over.terminal
        and (over.status, over.duration_s)
        == (
            "completed",
            75,
        )
    )
    assert over.ended_at is not None and over.ended_at.utcoffset() is not None

    missed = {"call_uuid": "c-1", "call_duration": 0, "hangup_cause_name": "Busy Line"}
    busy = await PlivoCarrier(_client(_always(200, missed), [])).call("c-1")
    assert busy is not None and busy.status == "busy"

    def live(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("status") == "live":
            return httpx.Response(200, json={"call_uuid": "c-1", "call_status": "in-progress"})
        return httpx.Response(404, json={})

    talking = await PlivoCarrier(_client(live, [])).call("c-1")
    assert talking is not None and not talking.terminal
    assert await PlivoCarrier(_client(_always(404), [])).call("c-1") is None


async def test_exotel_says_how_a_call_went_and_its_bare_times_are_nobodys_instant() -> None:
    row = {
        "Call": {
            "Sid": "ex-1",
            "Status": "completed",
            "EndTime": "2026-12-02 10:01:15",
            "Duration": "80",
            "Details": {"ConversationDuration": "0", "Legs": [{"Leg": {"OnCallDuration": 61}}]},
        }
    }
    over = await ExotelCarrier(_client(_always(200, row), [])).call("ex-1")
    assert over is not None and over.terminal and over.duration_s == 61 and over.ended_at is None
    assert await ExotelCarrier(_client(_always(404), [])).call("ex-1") is None


async def test_plivo_numbers_are_listed_whole_and_pointed_at_one_application() -> None:
    sent: list[httpx.Request] = []
    made = {"app_name": "calevate-calls", "app_id": "77", "answer_url": "https://old"}

    def answer(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/Number/"):
            first = request.url.params["offset"] == "0"
            rows = [{"number": f"9180400000{i:02d}", "voice_enabled": True} for i in range(21)]
            return httpx.Response(
                200,
                json={"objects": rows[:20] if first else rows[20:], "meta": {"total_count": 21}},
            )
        if request.method == "GET":
            return httpx.Response(200, json={"objects": [made]})
        return httpx.Response(200, json={})

    plivo = PlivoCarrier(_client(answer, sent))
    assert len(await plivo.numbers()) == 21
    sent.clear()
    await plivo.answer_here(OURS, OURS[1:], on=True)
    changed = [json.loads(r.content) for r in sent if r.method == "POST"]
    assert "/plivo/answer?" in changed[0]["answer_url"] and changed[1] == {"app_id": "77"}


async def test_a_number_is_searched_bought_and_let_go_on_either_carrier() -> None:
    found = {"objects": [{"number": OURS[1:], "voice_enabled": True, "city": "Hyderabad"}]}
    (one,) = await PlivoCarrier(_client(_always(200, found), [])).search(NumberSearch())
    assert (one.e164, one.region) == (OURS, "Hyderabad")
    listed = {"data": [{"sid": "n-1", "phone_number": OURS, "region": "AP"}]}
    exotel = ExotelCarrier(_client(_always(200, listed), []))
    assert [n.e164 for n in await exotel.search(NumberSearch())] == [OURS]
    assert [n.engine_number_ref for n in await exotel.numbers()] == ["n-1"]
    bought = await ExotelCarrier(
        _client(_always(200, {"sid": "n-1", "phone_number": OURS}), [])
    ).buy(NumberSpec(e164=OURS))
    assert bought.engine_number_ref == "n-1"
    sent: list[httpx.Request] = []
    made = {"objects": [], "app_id": "77"}
    plivo = PlivoCarrier(_client(_always(200, made), sent))
    with pytest.raises(ProblemError) as unnamed:
        await plivo.buy(NumberSpec(e164=OURS))
    assert unnamed.value.code == "number_application_not_accepted" and not sent
    await plivo.buy(NumberSpec(e164=OURS, application_ref="app-1"))
    assert json.loads(sent[-1].content) == {"app_id": "77", "compliance_application_id": "app-1"}
    for carrier in (PlivoCarrier, ExotelCarrier):
        await carrier(_client(_always(404), [])).release(OURS, "n-1")


async def test_a_rent_plivo_states_in_rupees_is_never_shown_as_that_many_dollars(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    found = {
        "objects": [
            {"number": "918035330001", "voice_enabled": True, "monthly_rental_rate": "200.00"}
        ]
    }
    plivo = PlivoCarrier(_client(_always(200, found), []))
    (unsaid,) = await plivo.search(NumberSearch())
    assert unsaid.monthly_price_usd == Decimal("200.00"), "as the vendor's page has it"
    monkeypatch.setattr(get_settings(), "plivo_price_list_currency", "INR")
    (said,) = await plivo.search(NumberSearch())
    assert said.monthly_price_usd == (Decimal("200") / usd_inr_rate_now().rate).quantize(
        Decimal("0.0001")
    )


async def test_exotel_points_a_number_at_the_flow_and_says_when_there_is_none(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent: list[httpx.Request] = []
    exotel = ExotelCarrier(_client(_always(200), sent))
    await exotel.answer_here(OURS, "n-1", on=True)
    assert parse_qs(sent[0].content.decode())["VoiceUrl"][0].endswith("/926")
    monkeypatch.setattr(get_settings(), "exotel_flow_id", "")
    with pytest.raises(ProblemError) as missing:
        await exotel.answer_here(OURS, "n-1", on=True)
    assert missing.value.code == "carrier_not_configured"
    await exotel.answer_here(OURS, "n-1", on=False)


@pytest.mark.parametrize(
    ("fields", "status"),
    [
        ({"CallStatus": "completed", "Duration": "30", "AnswerTime": "x"}, "completed"),
        ({"CallStatus": "completed", "HangupCauseName": "Rejected"}, "busy"),
        ({"CallStatus": "completed", "HangupCauseName": "Ring Timeout Reached"}, "no_answer"),
        ({"CallStatus": "completed", "HangupCauseName": "Concurrency Limit Breached"}, "failed"),
        ({"CallStatus": "completed", "HangupCauseName": "Canceled (Out Of Credits)"}, "failed"),
        ({"CallStatus": "completed", "HangupCauseName": "Unknown Caller ID"}, "failed"),
        ({"CallStatus": "completed", "HangupCauseName": "Violates Media Anchoring"}, "failed"),
        ({"CallStatus": "completed", "HangupCauseName": "Unallocated number"}, "failed"),
        ({"CallStatus": "busy"}, "busy"),
        ({"CallStatus": "no-answer"}, "no_answer"),
        ({"CallStatus": "ringing"}, "ringing"),
    ],
)
def test_plivos_words_for_an_unanswered_call_are_read_from_its_cause(
    fields: dict[str, str], status: CallStatus
) -> None:
    event = read_event("plivo", {"CallUUID": "c-1", **fields})
    assert event is not None and event.status == status


def test_a_callback_naming_no_call_or_no_status_we_know_is_not_an_event() -> None:
    assert read_event("plivo", {"CallStatus": "completed"}) is None
    assert read_event("plivo", {"CallUUID": "c", "CallStatus": "dancing"}) is None
    assert read_event("exotel", {"CallSid": "c"}) is None


# --- what they ask and tell us ------------------------------------------------------------------


@pytest.fixture
async def hooks() -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=voice_app),
        base_url="http://hooks",
        event_hooks={"request": [sign_as_plivo]},
    ) as client:
        yield client


@pytest.fixture
def queued(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    jobs: list[dict[str, Any]] = []

    async def enqueue(job: str, payload: dict[str, Any], *args: Any, **kwargs: Any) -> str:
        jobs.append({"job": job, **payload})
        return str(kwargs.get("job_id"))

    monkeypatch.setattr(webhook_routes, "enqueue", enqueue)
    return jobs


def _at(path: str, **query: str) -> str:
    key = {"callback_key": engine_callback_secret("pipecat"), **query}
    return f"{CARRIER_PATH}/{path}?{httpx.QueryParams(key)}"


def _stream(document: str) -> Any:
    found = re.search(r"<Stream[^>]*>([^<]+)</Stream>", document)
    assert found is not None, document
    return _claim_in(found.group(1).replace("&amp;", "&"))


async def test_the_answer_to_plivo_says_which_call_this_is(hooks: httpx.AsyncClient) -> None:
    call = f"c-{uuid.uuid4()}"
    form = {"CallUUID": call, "From": CALLER[1:], "To": OURS[1:]}
    placed = _stream((await hooks.post(_at("plivo/answer", ref=REF), data=form)).text)
    assert (placed.engine_call_id, placed.carrier_call_id) == (REF, call)
    answer = await hooks.post(_at("plivo/answer"), data=form)
    came_in = _stream(answer.text)
    assert came_in.engine_call_id is None and came_in.carrier_call_id == call
    assert (came_in.from_number, came_in.to_number) == (CALLER[1:], OURS[1:])
    assert CALLER[3:] not in answer.text and 'bidirectional="true"' in answer.text


async def test_a_caller_from_abroad_keeps_their_own_number(hooks: httpx.AsyncClient) -> None:
    """A Singapore number is ten digits with its country, as an Indian one is without."""
    abroad = "+6581234567"
    form = {"CallUUID": f"c-{uuid.uuid4()}", "From": abroad, "To": OURS[1:]}
    came_in = _stream((await hooks.post(_at("plivo/answer"), data=form)).text)
    assert plus(came_in.from_number) == abroad
    event = read_event("plivo", {**form, "CallStatus": "completed", "Duration": "9"})
    assert event is not None and event.from_number == abroad
    for indian in ("9876543210", "09876543210", "919876543210", "+91 98765 43210"):
        assert plus(indian) == "+919876543210"


async def test_a_call_with_nowhere_to_go_hears_busy_and_we_hear_about_it(
    hooks: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "voice_worker_stream_url", "")
    answer = await hooks.post(_at("plivo/answer"), data={"CallUUID": "c-1"})
    assert answer.status_code == 200 and '<Hangup reason="busy"/>' in answer.text
    assert (await hooks.post(_at("exotel/answer"), json={"CallSid": "e"})).status_code >= 500


async def test_an_answer_that_names_no_call_hangs_up(hooks: httpx.AsyncClient) -> None:
    answer = await hooks.post(_at("plivo/answer"), data={"From": CALLER[1:]})
    assert answer.status_code == 200 and "<Hangup" in answer.text and "<Stream" not in answer.text


async def test_a_body_too_large_or_broken_is_never_read_as_a_call(
    hooks: httpx.AsyncClient, queued: list[dict[str, Any]]
) -> None:
    huge = b"x" * (webhook_routes.WEBHOOK_ACK.max_body_bytes + 1)
    assert (await hooks.post(_at("exotel/status"), content=huge)).status_code == 413
    broken = {"content-type": "multipart/form-data"}  # no boundary, so nothing can be split
    answer = await hooks.post(_at("exotel/status"), content=b"--a", headers=broken)
    assert answer.status_code == 200
    assert queued == []


async def test_without_a_usable_key_of_ours_nobody_is_answered_and_we_hear_about_it(
    hooks: httpx.AsyncClient, queued: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A server started with a broken intake key refuses every phone company's request, which
    is a fault of ours and not a stranger at the door."""
    at = _at("plivo/hangup")
    monkeypatch.setattr(get_settings(), "engine_intake_kek", "not a key")
    raised: list[str] = []
    monkeypatch.setattr(carrier_routes, "alert", lambda _stage, code, **_kw: raised.append(code))
    assert (await hooks.post(at, data={"CallUUID": "c"})).status_code >= 500
    assert raised == ["webhook_intake_unavailable"] and queued == []
    # The same for the engine whose address carries the same kind of key.
    verdict = verify_source("bolna", "203.0.113.9", "x")
    assert not verdict.ok and verdict.reason == "engine_intake_kek_unusable"


async def test_the_answer_to_exotel_is_an_address(hooks: httpx.AsyncClient) -> None:
    asked = {"CallSid": "ex-9", "CallFrom": "09876500011", "CallTo": OURS}
    answer = await hooks.get(_at("exotel/answer", **asked))
    claim = _claim_in(answer.json()["url"])
    assert (claim.carrier_call_id, claim.from_number) == ("ex-9", "09876500011")
    assert claim.engine_call_id is None
    ours = await hooks.get(_at("exotel/answer", **asked, Direction="outbound-dial"))
    claim = _claim_in(ours.json()["url"])
    assert (claim.carrier_call_id, claim.engine_call_id, claim.from_number) == ("ex-9", "", "")
    assert (await hooks.get(_at("exotel/answer"))).status_code == 422


@pytest.mark.parametrize(
    "path",
    [
        "plivo/answer",
        "plivo/hand-over",
        "plivo/hangup",
        "plivo/hand-over-result",
        "plivo/hand-over-after",
        "exotel/answer",
        "exotel/hand-over-result",
        "exotel/status",
    ],
)
@pytest.mark.parametrize("key", ["", "wrong"])
async def test_nobody_without_our_key_is_answered(
    hooks: httpx.AsyncClient, queued: list[dict[str, Any]], path: str, key: str
) -> None:
    with alert_scope() as raised:
        answer = await hooks.post(
            f"{CARRIER_PATH}/{path}?callback_key={key}",
            data={"CallUUID": "c", "CallSid": "c", "CallStatus": "completed"},
        )
    assert answer.status_code == 401 and queued == []
    assert raised == ["webhook_source_rejected"]


async def test_the_hand_over_document_rings_only_the_person_we_signed_for(
    hooks: httpx.AsyncClient,
) -> None:
    address = hand_over_address(
        "http://hooks", "plivo", ref=REF, to=STAFF, caller_id=OURS, number=1
    )
    document = (await hooks.post(address)).text
    assert f"<Number>{STAFF[1:]}</Number>" in document and f'callerId="{OURS[1:]}"' in document
    assert f'timeLimit="{get_settings().hand_over_max_minutes * 60}"' in document
    moved = address.replace(REF.split(":")[2], str(uuid.uuid4()))
    unsigned = re.sub(r"signature=[^&]+", "signature=0", address)
    for wrong in (moved, unsigned):
        assert "<Dial" not in (await hooks.post(wrong)).text


async def test_a_caller_nobody_picked_up_for_is_sent_back_to_the_agent(
    hooks: httpx.AsyncClient, queued: list[dict[str, Any]]
) -> None:
    """Plivo asks the Dial's own address what happens next. A conversation that is over and a
    caller who hung up on the ringing have nothing next."""
    address = hand_over_address(
        "http://hooks", "plivo", ref=REF, to=STAFF, caller_id=OURS, number=2
    )
    dial = ElementTree.fromstring((await hooks.post(address)).text).find("Dial")
    assert dial is not None and dial.get("redirect") == "true"
    after = str(dial.get("action")).split("example.test")[-1]
    for status in ("busy", "failed", "timeout", "no-answer"):
        call = f"c-{uuid.uuid4()}"
        back = await hooks.post(after, data={"DialALegUUID": call, "DialStatus": status})
        claim = _stream(back.text)
        assert (claim.engine_call_id, claim.carrier_call_id, claim.came_back) == (REF, call, True)
        assert _fields_of(queued[-1])["transfer"] == "2"
    for status in ("completed", "cancel"):
        over = await hooks.post(after, data={"DialALegUUID": "c-1", "DialStatus": status})
        assert "<Stream" not in over.text and "<Hangup/>" in over.text


@pytest.mark.parametrize(
    "failure",
    [
        ProblemError(kind="transient", code="x", title="x", detail="x"),
        # The queue or the database refusing outright, not past a deadline.
        RedisConnectionError("down"),
    ],
)
async def test_the_caller_goes_back_even_when_nothing_can_be_written_down(
    hooks: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, failure: Exception
) -> None:
    async def full(*_: Any, **__: Any) -> dict[str, str]:
        raise failure

    monkeypatch.setattr(carrier_routes, "settle", full)
    back = await hooks.post(
        _at("plivo/hand-over-after", ref=REF),
        data={"DialALegUUID": f"c-{uuid.uuid4()}", "DialStatus": "busy"},
    )
    assert _stream(back.text).came_back


async def _asgi_post(path: str, body: bytes, events: list[str]) -> bytes:
    """Drive the app at the ASGI layer, so `events` shows when the response left beside
    whatever the test's fakes append: an HTTP client returns only once the app has finished."""
    target, _, query = path.partition("?")
    signed = plivo_headers(
        get_settings().webhook_base_url + path, params=dict(parse_qsl(body.decode()))
    )
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": target,
        "raw_path": target.encode(),
        "query_string": query.encode(),
        "root_path": "",
        "headers": [
            (b"host", b"hooks"),
            (b"content-type", b"application/x-www-form-urlencoded"),
            (b"content-length", str(len(body)).encode()),
            *((name.lower().encode(), value.encode()) for name, value in signed.items()),
        ],
        "client": ("127.0.0.1", 1),
        "server": ("hooks", 80),
    }
    sent = [{"type": "http.request", "body": body, "more_body": False}]
    document = bytearray()

    async def receive() -> dict[str, Any]:
        return sent.pop(0) if sent else {"type": "http.disconnect"}

    async def send(message: dict[str, Any]) -> None:
        if message["type"] == "http.response.body":
            document.extend(message.get("body", b""))
            if not message.get("more_body"):
                events.append("document sent")

    await voice_app(scope, receive, send)
    return bytes(document)


async def test_the_hand_over_document_is_sent_before_the_leg_is_noted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events: list[str] = []

    async def note(*_: Any, **__: Any) -> dict[str, str]:
        events.append("noted")
        return {"status": "accepted"}

    monkeypatch.setattr(carrier_routes, "settle", note)
    document = await _asgi_post(
        _at("plivo/hand-over-after", ref=REF), b"DialALegUUID=c&DialStatus=busy", events
    )
    assert _stream(document.decode()).came_back
    assert events == ["document sent", "noted"]


async def test_a_note_that_cannot_be_written_is_logged_after_the_document(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events: list[str] = []

    async def broken(*_: Any, **__: Any) -> dict[str, str]:
        events.append("tried")
        raise RedisConnectionError("down")

    class Log:
        def warning(self, event: str, **kwargs: Any) -> None:
            events.append(f"{event} {kwargs.get('extra')}")

    monkeypatch.setattr(carrier_routes, "settle", broken)
    monkeypatch.setattr(carrier_routes, "log", Log())
    document = await _asgi_post(
        _at("plivo/hand-over-after", ref=REF), b"DialALegUUID=c&DialStatus=completed", events
    )
    assert "<Hangup/>" in document.decode()
    assert events == [
        "document sent",
        "tried",
        "carrier_hand_over_unnoted {'code': 'ConnectionError'}",
    ]


async def test_a_note_after_the_document_is_not_measured_as_an_ack(
    hooks: httpx.AsyncClient, queued: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    acks: list[str] = []
    monkeypatch.setattr(
        carrier_routes,
        "WEBHOOK_ACK",
        dataclasses.replace(
            carrier_routes.WEBHOOK_ACK, record=lambda _ms, *, provider: acks.append(provider)
        ),
    )
    back = await hooks.post(
        _at("plivo/hand-over-after", ref=REF),
        data={"DialALegUUID": f"c-{uuid.uuid4()}", "DialStatus": "busy"},
    )
    assert back.status_code == 200 and queued[-1]["kind"] == "person"
    assert acks == ["pipecat"]


async def test_exotel_is_told_who_to_ring_only_while_a_caller_is_being_put_through(
    hooks: httpx.AsyncClient, queued: list[dict[str, Any]]
) -> None:
    call = uuid.uuid4().hex
    asked = _at("exotel/hand-over", CallSid=call)
    assert (await hooks.get(asked)).json() == {"destination": {"numbers": []}}
    await ExotelCarrier().hand_over(call, ref=REF, to=STAFF, caller_id=OURS, number=1)
    assert STAFF[3:] not in str(await get_redis().get(waiting_transfer_key(call)))
    said = (await hooks.get(asked)).json()
    assert said["destination"] == {"numbers": [STAFF]} and said["outgoing_phone_number"] == OURS
    assert (await hooks.get(_at("exotel/hand-over", CallSid=uuid.uuid4().hex))).json() == {
        "destination": {"numbers": []}
    }
    assert (await hooks.get(f"{CARRIER_PATH}/exotel/hand-over?CallSid={call}")).status_code == 401

    told = said["dial_passthru_event_url"].split("example.test")[-1]
    began = await hooks.get(f"{told}&CallSid={call}&DialCallStatus=in-progress")
    assert began.status_code == 200 and queued == []
    await hooks.get(f"{told}&CallSid={call}&DialCallStatus=completed&DialCallDuration=40")
    assert (queued[0]["kind"], queued[0]["ref"]) == ("person", REF)


async def test_exotel_is_told_to_ring_nobody_when_we_cannot_tell_who(
    hooks: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    nobody = {"destination": {"numbers": []}}
    assert (await hooks.get(_at("exotel/hand-over"))).json() == nobody

    def down() -> Any:
        raise RedisConnectionError("down")

    monkeypatch.setattr(carrier_routes, "get_redis", down)
    unread = await hooks.get(_at("exotel/hand-over", CallSid="e-1"))
    assert (unread.status_code, unread.json()) == (200, nobody)


async def test_a_caller_who_cannot_come_back_to_the_agent_is_hung_up_and_we_hear_about_it(
    hooks: httpx.AsyncClient, queued: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    raised: list[str] = []
    monkeypatch.setattr(carrier_routes, "alert", lambda _stage, code, **_kw: raised.append(code))
    monkeypatch.setattr(get_settings(), "voice_worker_stream_url", "")
    back = await hooks.post(
        _at("plivo/hand-over-after", ref=REF),
        data={"DialALegUUID": f"c-{uuid.uuid4()}", "DialStatus": "busy"},
    )
    assert back.status_code == 200 and "<Hangup/>" in back.text and "<Stream" not in back.text
    assert raised == ["voice_call_not_answerable"] and queued[-1]["kind"] == "person"


def test_exotels_own_account_of_a_transferred_call_has_both_legs() -> None:
    event = read_event(
        "exotel",
        {
            "CallSid": "e",
            "Status": "completed",
            "ConversationDuration": 60,
            "Legs": [
                {"OnCallDuration": 100, "Status": "completed"},
                {"OnCallDuration": 60, "Status": "completed"},
            ],
        },
    )
    assert event is not None
    assert (event.duration_s, event.person_status, event.person_s) == (100, "completed", 60)


def _fields_of(job: dict[str, Any]) -> dict[str, Any]:
    return dict(
        json.loads(open_delivery(job["delivery"], engine="pipecat", execution_id=job["key_id"]))
    )


async def test_a_callback_is_queued_once_with_its_body_sealed(
    hooks: httpx.AsyncClient, queued: list[dict[str, Any]]
) -> None:
    call = f"c-{uuid.uuid4()}"
    form = {"CallUUID": call, "CallStatus": "completed", "From": CALLER[1:], "To": OURS[1:]}
    for _ in range(2):
        answer = await hooks.post(_at("plivo/hangup", ref=REF), data=form)
        assert answer.status_code == 202, answer.text
    (job,) = queued
    assert (job["job"], job["kind"], job["ref"]) == ("settle_carrier_event", "over", REF)
    assert CALLER[3:] not in json.dumps({k: v for k, v in job.items() if k != "delivery"})
    assert CALLER[3:] not in json.dumps(job["delivery"], default=str)
    assert _fields_of(job) == form


@pytest.mark.parametrize("shape", ["json", "form", "multipart"])
async def test_exotels_callback_is_read_in_each_form_it_comes_in(
    hooks: httpx.AsyncClient, queued: list[dict[str, Any]], shape: str
) -> None:
    call = f"ex-{uuid.uuid4()}"
    legs = [{"OnCallDuration": "41", "Status": "completed"}]
    flat = {
        "CallSid": call,
        "Status": "completed",
        "Legs[0][OnCallDuration]": "41",
        "Legs[0][Status]": "completed",
    }
    sent: dict[str, Any] = {
        "json": {"json": {"CallSid": call, "Status": "completed", "Legs": legs}},
        "form": {"data": flat},
        "multipart": {"files": {name: (None, value) for name, value in flat.items()}},
    }[shape]
    answer = await hooks.post(_at("exotel/status", ref=REF), **sent)
    assert answer.status_code == 200, answer.text
    event = read_event("exotel", _fields_of(queued[0]))
    assert event is not None and (event.status, event.duration_s) == ("completed", 41)


async def test_the_persons_result_is_its_own_event(
    hooks: httpx.AsyncClient, queued: list[dict[str, Any]]
) -> None:
    """Also when each carries the caller's own `CallStatus`, which is the same on all of them:
    the one with the person's seconds must not be taken for a repeat."""
    call = f"c-{uuid.uuid4()}"
    theirs = {"DialALegUUID": call, "CallUUID": call, "CallStatus": "in-progress"}
    for more in (
        {"DialAction": "answer"},
        {"DialAction": "hangup", "DialBLegDuration": "90"},
        {"DialStatus": "completed"},
    ):
        await hooks.post(_at("plivo/hand-over-result", ref=REF), data={**theirs, **more})
    assert [(job["kind"], job["ref"]) for job in queued] == [("person", REF)] * 3
    assert len({job["key_id"] for job in queued}) == 1


async def test_a_callback_naming_no_call_is_acknowledged_and_alarmed(
    hooks: httpx.AsyncClient, queued: list[dict[str, Any]]
) -> None:
    json_body = {"content-type": "application/json"}
    with alert_scope() as raised:
        answer = await hooks.post(_at("plivo/hangup"), content=b"{", headers=json_body)
    assert answer.status_code == 202 and queued == [] and raised == ["webhook_unkeyable"]


async def test_an_edited_ref_is_not_believed(
    hooks: httpx.AsyncClient, queued: list[dict[str, Any]]
) -> None:
    form = {"CallUUID": f"c-{uuid.uuid4()}", "CallStatus": "busy"}
    await hooks.post(_at("plivo/hangup", ref="pipecat:../x"), data=form)
    assert queued[0]["ref"] == ""
    assert carrier_routes.CARRIER_EVENT_JOB == "settle_carrier_event"


# --- when a look-up around a caller fails -------------------------------------------------------


def _fails(error: Exception) -> Callable[..., Any]:
    async def fail(*_: Any, **__: Any) -> Any:
        raise error

    return fail


def _refuses(error: Exception) -> Callable[..., Any]:
    def refuse(*_: Any, **__: Any) -> Any:
        raise error

    return refuse


async def test_a_reading_that_does_not_come_in_time_tries_the_loop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def slow() -> None:
        await asyncio.sleep(1)

    monkeypatch.setattr(carrier_routes, "READING_LOOK_S", 0.01)
    monkeypatch.setattr(carrier_routes, "kept_reading", slow)
    assert await carrier_routes._loop_stands() == "takes_calls"


async def test_a_phone_or_a_past_call_that_cannot_be_read_is_nothing_to_act_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(carrier_routes, "phone_for", _fails(RuntimeError("down")))
    monkeypatch.setattr(carrier_routes, "loop_has_had", _fails(RuntimeError("down")))
    assert await carrier_routes._phone_instead({"From": CALLER[1:], "To": OURS[1:]}) is None
    assert await carrier_routes._was_ours("c-1") is False


async def test_a_phoned_business_that_cannot_be_noted_is_alarmed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    raised: list[str] = []
    monkeypatch.setattr(carrier_routes, "_take_in", _fails(RuntimeError("down")))
    monkeypatch.setattr(carrier_routes, "alert", lambda _stage, code, **_kw: raised.append(code))
    await carrier_routes._note_phoned("plivo", "c-1", SimpleNamespace(ref=REF))
    assert raised == ["voice_phoned_unnoted"]


async def test_somebody_we_rang_with_no_address_to_stream_to_is_hung_up(
    hooks: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def stands() -> str:
        return "takes_calls"

    monkeypatch.setattr(carrier_routes, "_loop_stands", stands)
    monkeypatch.setattr(
        carrier_routes,
        "stream_address",
        _refuses(ProblemError(kind="transient", code="x", title="x", detail="x")),
    )
    monkeypatch.setattr(carrier_routes, "_plivo_instead", _fails(AssertionError("not a caller")))
    answer = await hooks.post(_at("plivo/answer", ref=REF), data={"CallUUID": "c-1"})
    assert "<Stream" not in answer.text and "<Dial" not in answer.text


async def test_a_second_chance_that_cannot_be_signed_lets_somebody_we_rang_go(
    hooks: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def stands() -> str:
        return "takes_calls"

    async def lost(_call_id: str) -> Any:
        return SimpleNamespace(again=True, ref=REF)

    monkeypatch.setattr(carrier_routes, "_loop_stands", stands)
    monkeypatch.setattr(carrier_routes, "held", lost)
    monkeypatch.setattr(carrier_routes, "again_claim", _refuses(ValueError("unsigned")))
    over = await hooks.post(
        _at("plivo/stream-over", ref=REF), data={"CallUUID": "c-1", "CallStatus": "in-progress"}
    )
    assert "<Stream" not in over.text and "<Hangup/>" in over.text


async def test_a_caller_nobody_picked_up_for_while_our_loop_takes_nobody_hears_the_sorry(
    hooks: httpx.AsyncClient, queued: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    async def down() -> str:
        return "down"

    monkeypatch.setattr(carrier_routes, "_loop_stands", down)
    address = hand_over_address(
        "http://hooks", "plivo", ref=REF, to=STAFF, caller_id=OURS, number=1
    )
    dial = ElementTree.fromstring((await hooks.post(address)).text).find("Dial")
    assert dial is not None
    after = str(dial.get("action")).split("example.test")[-1]
    back = await hooks.post(after, data={"DialALegUUID": "c-1", "DialStatus": "busy"})
    assert back.text == carrier_routes._SORRY


async def test_exotel_notes_a_caller_our_loop_cannot_take_and_still_gives_the_address(
    hooks: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    noted: list[tuple[str, str]] = []

    async def full() -> str:
        return "full"

    async def note(call_id: str, why: str) -> None:
        noted.append((call_id, why))

    monkeypatch.setattr(carrier_routes, "_loop_stands", full)
    monkeypatch.setattr(carrier_routes, "note_untaken", note)
    asked = {"CallSid": "ex-7", "CallFrom": "09876500011", "CallTo": OURS}
    answer = await hooks.get(_at("exotel/answer", **asked))
    assert _claim_in(answer.json()["url"]).carrier_call_id == "ex-7"
    assert noted == [("ex-7", "loop_full")]
