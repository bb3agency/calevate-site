"""The warm hand-over on Plivo (`engine/plivo_mpc`): the person hears who is calling and why, and
joins only by pressing the key; anybody who does not leaves the caller with the agent. Plivo is a
mocked transport throughout."""

from __future__ import annotations

import base64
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
from apps.api.engine import plivo_mpc
from apps.api.engine.carriers import PlivoCarrier
from apps.api.reliability import warm_hand_over as warm
from apps.api.reliability.call_claims import CARRIER_PATH, read_claim
from apps.api.reliability.engine_intake_keys import engine_callback_secret
from apps.workers import warm_hand_over as worker
from arq import Retry
from main import app as voice_app
from redis.exceptions import RedisError
from tests.own_loop_fakes import LOOP_SETTINGS, plivo_holds_the_test_token, sign_as_plivo
from whyb_shared import spoken_lines

OURS, STAFF = "+918040000001", "+919876500099"


@pytest.fixture(autouse=True)
def _deployment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in LOOP_SETTINGS.items():
        monkeypatch.setattr(get_settings(), name, value)
    monkeypatch.setattr(carrier_routes, "plivo_tokens", plivo_holds_the_test_token)


@pytest.fixture
def call() -> tuple[str, uuid.UUID]:
    call_id = uuid.uuid4()
    return f"pipecat:{uuid.uuid4()}:{call_id}", call_id


@pytest.fixture
async def hooks() -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=voice_app),
        base_url="http://hooks",
        event_hooks={"request": [sign_as_plivo]},
    ) as client:
        yield client


@pytest.fixture
def queued(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, dict[str, Any], dict[str, Any]]]:
    seen: list[tuple[str, dict[str, Any], dict[str, Any]]] = []

    async def enqueue(job: str, payload: dict[str, Any], **more: Any) -> str:
        seen.append((job, payload, more))
        return "queued"

    monkeypatch.setattr(carrier_routes, "enqueue", enqueue)
    monkeypatch.setattr(plivo_mpc, "enqueue", enqueue)
    return seen


@pytest.fixture
def noted(monkeypatch: pytest.MonkeyPatch) -> list[tuple[dict[str, Any], str]]:
    seen: list[tuple[dict[str, Any], str]] = []

    async def note(fields: dict[str, Any], ref: str) -> None:
        seen.append((fields, ref))

    monkeypatch.setattr(carrier_routes, "_note_person_leg", note)
    return seen


def _at(path: str, **query: str) -> str:
    key = {"callback_key": engine_callback_secret("pipecat"), **query}
    return f"{CARRIER_PATH}/{path}?{httpx.QueryParams(key)}"


def _path(address: str | None) -> str:
    return urlsplit(address or "").path


Answer = Callable[[httpx.Request], httpx.Response]


def _plivo(answer: Answer, sent: list[httpx.Request]) -> PlivoCarrier:
    def handle(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return answer(request)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handle), base_url="https://p.test")
    return PlivoCarrier(client)


def _accepts(request: httpx.Request) -> httpx.Response:
    if request.method == "DELETE":
        return httpx.Response(204)
    if "/Participant/" in request.url.path:
        return httpx.Response(201, json={"request_uuid": "person-leg-1", "message": "ok"})
    return httpx.Response(202, json={"message": "transferred"})


# --- starting it ----------------------------------------------------------------------------


async def test_the_caller_is_moved_first_and_the_person_is_rung_with_the_whisper_and_a_key(
    call: tuple[str, uuid.UUID], queued: list[Any]
) -> None:
    ref, call_id = call
    sent: list[httpx.Request] = []
    words = "Your phone assistant is putting a caller through to you. Press 1 to take the call."
    await plivo_mpc.put_through(
        _plivo(_accepts, sent),
        "caller-leg",
        ref=ref,
        call_id=call_id,
        to=STAFF,
        caller_id=OURS,
        number=1,
        whisper=words,
    )
    room = warm.room_name(call_id, 1)
    assert [(r.method, r.url.path.split("/MATEST")[-1]) for r in sent] == [
        ("POST", "/Call/caller-leg/"),
        ("DELETE", "/Call/caller-leg/Stream/"),
        ("POST", f"/MultiPartyCall/name_{room}/Participant/"),
    ]
    moved = json.loads(sent[0].content)
    assert moved["legs"] == "aleg" and _path(moved["aleg_url"]).endswith("/plivo/warm-caller")
    person = json.loads(sent[2].content)
    cfg = get_settings()
    assert (person["role"], person["from"], person["to"]) == ("agent", OURS[1:], STAFF[1:])
    assert person["confirm_key"] == cfg.warm_hand_over_accept_key
    assert _path(person["confirm_key_sound_url"]).endswith("/plivo/warm-whisper")
    assert person["ring_timeout"] == cfg.hand_over_ring_seconds
    assert person["start_mpc_on_enter"] is True and person["end_mpc_on_exit"] is True
    assert _path(person["call_status_callback_url"]).endswith("/plivo/warm-person")
    assert _path(person["status_callback_url"]).endswith("/plivo/warm-room")
    # Every address carries our key and says which call and transfer it is about.
    query = parse_qs(urlsplit(person["confirm_key_sound_url"]).query)
    assert query["ref"] == [ref] and query["transfer"] == ["1"]
    assert query["callback_key"] == [engine_callback_secret("pipecat")]
    assert await warm.whisper(room) == words
    assert await warm.person(room) == "person-leg-1"
    [(job, payload, more)] = queued
    assert job == plivo_mpc.SETTLE_JOB and payload == {"room": room, "ref": ref, "why": "deadline"}
    wait = cfg.hand_over_ring_seconds + cfg.warm_hand_over_accept_seconds
    assert more["_defer_by"].total_seconds() > wait


async def test_a_caller_the_phone_company_will_not_move_is_refused_and_nobody_is_rung(
    call: tuple[str, uuid.UUID], queued: list[Any]
) -> None:
    ref, call_id = call
    sent: list[httpx.Request] = []

    def refuses(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"error": "call not found"})

    with pytest.raises(ProblemError):
        await plivo_mpc.put_through(
            _plivo(refuses, sent),
            "gone-leg",
            ref=ref,
            call_id=call_id,
            to=STAFF,
            caller_id=OURS,
            number=1,
            whisper="words",
        )
    assert [r.method for r in sent] == ["POST"]
    assert queued == []


async def test_a_person_who_cannot_be_rung_ends_the_room_so_the_caller_comes_back(
    call: tuple[str, uuid.UUID], queued: list[Any]
) -> None:
    ref, call_id = call
    sent: list[httpx.Request] = []

    def no_person(request: httpx.Request) -> httpx.Response:
        if "/Participant/" in request.url.path:
            return httpx.Response(400, json={"error": "invalid destination"})
        return _accepts(request)

    await plivo_mpc.put_through(
        _plivo(no_person, sent),
        "caller-leg",
        ref=ref,
        call_id=call_id,
        to=STAFF,
        caller_id=OURS,
        number=2,
        whisper="words",
    )
    room = warm.room_name(call_id, 2)
    assert (sent[-1].method, sent[-1].url.path.split("/MATEST")[-1]) == (
        "DELETE",
        f"/MultiPartyCall/name_{room}/",
    )
    assert await warm.unanswered(room)


# --- the documents the phone company asks for -----------------------------------------------


async def test_the_caller_waits_in_a_room_that_starts_only_when_the_person_joins(
    hooks: httpx.AsyncClient, call: tuple[str, uuid.UUID]
) -> None:
    ref, call_id = call
    answer = await hooks.post(_at("plivo/warm-caller", ref=ref, transfer="1"), data={})
    document = ElementTree.fromstring(answer.text)
    assert [part.tag for part in document] == ["MultiPartyCall", "Redirect"]
    room = document.find("MultiPartyCall")
    assert room is not None and room.text == warm.room_name(call_id, 1)
    assert room.get("role") == "Customer"
    assert (room.get("startMpcOnEnter"), room.get("endMpcOnExit")) == ("false", "true")
    assert _path(room.get("waitMusicUrl")).endswith("/plivo/warm-hold")
    assert _path(room.get("statusCallbackUrl")).endswith("/plivo/warm-room")
    assert _path(document.findtext("Redirect")).endswith("/plivo/warm-after")


async def test_an_address_naming_no_call_of_ours_ends_the_call(hooks: httpx.AsyncClient) -> None:
    answer = await hooks.post(_at("plivo/warm-caller", ref="somebody", transfer="1"), data={})
    assert [part.tag for part in ElementTree.fromstring(answer.text)] == ["Hangup"]


@pytest.mark.parametrize("music", [None, "https://cdn.example.test/hold.mp3"])
async def test_the_caller_hears_the_music_set_or_silence(
    hooks: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, music: str | None
) -> None:
    monkeypatch.setattr(get_settings(), "warm_hand_over_hold_music_url", music)
    answer = await hooks.get(_at("plivo/warm-hold"))
    [sound] = list(ElementTree.fromstring(answer.text))
    if music:
        assert (sound.tag, sound.text, sound.get("loop")) == ("Play", music, "0")
    else:
        assert sound.tag == "Wait" and int(sound.get("length") or 0) > 30


async def test_the_person_hears_the_whisper_and_lost_words_still_say_which_key(
    hooks: httpx.AsyncClient, call: tuple[str, uuid.UUID]
) -> None:
    ref, call_id = call
    await warm.keep_whisper(warm.room_name(call_id, 1), "The caller is Ravi. Wants a refund.")
    answer = await hooks.post(_at("plivo/warm-whisper", ref=ref, transfer="1"), data={})
    spoken = ElementTree.fromstring(answer.text).find("Speak")
    assert spoken is not None and spoken.text == "The caller is Ravi. Wants a refund."
    assert spoken.get("loop") == "2"

    lost = await hooks.post(_at("plivo/warm-whisper", ref=ref, transfer="2"), data={})
    line = spoken_lines.lines("whisper")["en-IN"].format(about="", key="1")
    assert ElementTree.fromstring(lost.text).findtext("Speak") == line


# --- who joined and who left ----------------------------------------------------------------


async def test_a_person_who_joined_and_a_caller_who_left_is_a_conversation(
    hooks: httpx.AsyncClient,
    call: tuple[str, uuid.UUID],
    queued: list[Any],
    noted: list[Any],
) -> None:
    ref, call_id = call
    room = warm.room_name(call_id, 1)
    joined = {"EventName": "ParticipantJoin", "ParticipantRole": "Agent", "MPCName": room}
    assert (await hooks.post(_at("plivo/warm-room", ref=ref, transfer="1"), data=joined)).is_success
    assert await warm.joined_at(room) is not None
    left = {
        "EventName": "ParticipantExit",
        "ParticipantRole": "Customer",
        "ParticipantCallUUID": "caller-leg",
    }
    await hooks.post(_at("plivo/warm-room", ref=ref, transfer="1"), data=left)
    [(fields, noted_ref)] = noted
    assert noted_ref == ref
    assert (fields["DialALegUUID"], fields["DialStatus"], fields["transfer"]) == (
        "caller-leg",
        "completed",
        "1",
    )
    assert fields["DialBLegDuration"].isdigit()
    assert queued == []


@pytest.mark.parametrize(("unanswered", "status"), [(True, "no-answer"), (False, "cancel")])
async def test_a_caller_who_left_before_anybody_joined_lets_the_person_go(
    hooks: httpx.AsyncClient,
    call: tuple[str, uuid.UUID],
    queued: list[Any],
    noted: list[Any],
    unanswered: bool,
    status: str,
) -> None:
    """Gone because the person never took it, or because the caller hung up on the waiting."""
    ref, call_id = call
    room = warm.room_name(call_id, 1)
    if unanswered:
        assert await warm.mark_unanswered(room)
    left = {
        "EventName": "ParticipantExit",
        "ParticipantRole": "Customer",
        "ParticipantCallUUID": "caller-leg",
    }
    await hooks.post(_at("plivo/warm-room", ref=ref, transfer="1"), data=left)
    [(fields, _)] = noted
    assert fields["DialStatus"] == status and "DialBLegDuration" not in fields
    assert [(job, payload["why"]) for job, payload, _ in queued] == [
        (carrier_routes.WARM_JOB, "caller_left")
    ]


async def test_other_room_events_are_only_logged(
    hooks: httpx.AsyncClient, call: tuple[str, uuid.UUID], queued: list[Any], noted: list[Any]
) -> None:
    ref, call_id = call
    held = {"EventName": "ParticipantHold", "ParticipantRole": "Customer"}
    assert (await hooks.post(_at("plivo/warm-room", ref=ref, transfer="1"), data=held)).is_success
    assert await warm.joined_at(warm.room_name(call_id, 1)) is None
    assert (queued, noted) == ([], [])


@pytest.mark.parametrize(("status", "settles"), [("no-answer", True), ("ringing", False)])
async def test_the_persons_leg_ending_ends_the_waiting_at_once(
    hooks: httpx.AsyncClient,
    call: tuple[str, uuid.UUID],
    queued: list[Any],
    status: str,
    settles: bool,
) -> None:
    ref, call_id = call
    told = {"CallUUID": "person-leg-1", "CallStatus": status}
    await hooks.post(_at("plivo/warm-person", ref=ref, transfer="1"), data=told)
    expected = [{"room": warm.room_name(call_id, 1), "ref": ref, "why": "person_gone"}]
    assert [payload for _, payload, _ in queued] == (expected if settles else [])


async def test_a_settlement_redis_cannot_queue_still_answers(
    hooks: httpx.AsyncClient, call: tuple[str, uuid.UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The room's own deadline still ends the waiting, so the carrier is answered anyway."""
    ref, _ = call

    async def down(*args: Any, **kwargs: Any) -> str:
        raise RedisError("connection refused")

    monkeypatch.setattr(carrier_routes, "enqueue", down)
    told = {"CallUUID": "person-leg-1", "CallStatus": "no-answer"}
    answered = await hooks.post(_at("plivo/warm-person", ref=ref, transfer="1"), data=told)
    assert answered.is_success


# --- after the room -------------------------------------------------------------------------


async def test_after_a_conversation_the_call_ends(
    hooks: httpx.AsyncClient, call: tuple[str, uuid.UUID]
) -> None:
    ref, call_id = call
    await warm.note_joined(warm.room_name(call_id, 1))
    came = {"CallUUID": "caller-leg", "CallStatus": "in-progress"}
    answer = await hooks.post(_at("plivo/warm-after", ref=ref, transfer="1"), data=came)
    assert [part.tag for part in ElementTree.fromstring(answer.text)] == ["Hangup"]


async def test_nobody_joining_brings_the_caller_back_to_the_agent(
    hooks: httpx.AsyncClient, call: tuple[str, uuid.UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    ref, _ = call

    async def takes_calls() -> tuple[str, str]:
        return "takes_calls", "own_server"

    monkeypatch.setattr(carrier_routes, "_loop_stands", takes_calls)
    came = {"CallUUID": "caller-leg", "CallStatus": "in-progress"}
    answer = await hooks.post(_at("plivo/warm-after", ref=ref, transfer="1"), data=came)
    document = ElementTree.fromstring(answer.text)
    assert [part.tag for part in document] == ["Stream", "Redirect"]
    body = parse_qs(urlsplit(document.findtext("Stream") or "").query)["body"][0]
    said = json.loads(base64.urlsafe_b64decode(body))
    back = read_claim(said["c"], said["s"])
    assert back is not None and back.came_back and back.engine_call_id == ref


async def test_nobody_joining_while_our_loop_is_full_is_told_and_ended(
    hooks: httpx.AsyncClient, call: tuple[str, uuid.UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    ref, _ = call

    async def full() -> tuple[str, str]:
        return "full", "own_server"

    monkeypatch.setattr(carrier_routes, "_loop_stands", full)
    came = {"CallUUID": "caller-leg", "CallStatus": "in-progress"}
    answer = await hooks.post(_at("plivo/warm-after", ref=ref, transfer="1"), data=came)
    assert [part.tag for part in ElementTree.fromstring(answer.text)] == ["Speak", "Hangup"]


async def test_nobody_joining_with_no_call_service_address_is_told_and_ended(
    hooks: httpx.AsyncClient, call: tuple[str, uuid.UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    ref, _ = call

    async def takes_calls() -> tuple[str, str]:
        return "takes_calls", "own_server"

    def nowhere(*args: Any, **kwargs: Any) -> str:
        raise ProblemError.business_rule("voice_worker_unset", "No call service address is saved.")

    monkeypatch.setattr(carrier_routes, "_loop_stands", takes_calls)
    monkeypatch.setattr(carrier_routes, "stream_address", nowhere)
    came = {"CallUUID": "caller-leg", "CallStatus": "in-progress"}
    with alert_scope() as raised:
        answer = await hooks.post(_at("plivo/warm-after", ref=ref, transfer="1"), data=came)
    assert [part.tag for part in ElementTree.fromstring(answer.text)] == ["Speak", "Hangup"]
    assert raised == ["voice_call_not_answerable"]


async def test_a_caller_already_gone_is_not_brought_back(
    hooks: httpx.AsyncClient, call: tuple[str, uuid.UUID]
) -> None:
    ref, _ = call
    came = {"CallUUID": "caller-leg", "CallStatus": "completed"}
    answer = await hooks.post(_at("plivo/warm-after", ref=ref, transfer="1"), data=came)
    assert [part.tag for part in ElementTree.fromstring(answer.text)] == ["Hangup"]


# --- the worker that ends a room nobody joined ----------------------------------------------


@pytest.fixture
def phone(monkeypatch: pytest.MonkeyPatch) -> list[httpx.Request]:
    sent: list[httpx.Request] = []
    line = _plivo(_accepts, sent)
    monkeypatch.setattr(worker, "carrier", lambda name: line)
    return sent


def _asked(sent: list[httpx.Request]) -> list[tuple[str, str]]:
    return [(r.method, r.url.path.split("/MATEST")[-1]) for r in sent]


@pytest.mark.parametrize("why", ["deadline", "person_gone"])
async def test_a_room_nobody_joined_is_ended_with_the_persons_leg(
    call: tuple[str, uuid.UUID], phone: list[httpx.Request], why: str
) -> None:
    ref, call_id = call
    room = warm.room_name(call_id, 1)
    await warm.keep_person(room, "person-leg-1")
    outcome = await worker.settle_warm_hand_over({}, {"room": room, "ref": ref, "why": why})
    assert outcome == "caller_back"
    assert _asked(phone) == [
        ("DELETE", "/Call/person-leg-1/"),
        ("DELETE", f"/MultiPartyCall/name_{room}/"),
    ]
    assert await warm.unanswered(room)


async def test_a_room_the_phone_company_did_not_end_is_ended_on_the_next_try(
    call: tuple[str, uuid.UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The deadline is the last thing that ends the room: a caller left in it holds for good."""
    ref, call_id = call
    down = True

    def answers(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={}) if down else _accepts(request)

    line = _plivo(answers, [])
    monkeypatch.setattr(worker, "carrier", lambda name: line)
    payload = {"room": warm.room_name(call_id, 1), "ref": ref, "why": "deadline"}
    for attempt in (1, 2):
        with pytest.raises(Retry):
            await worker.settle_warm_hand_over({"job_try": attempt}, payload)
    with pytest.raises(ProblemError):
        await worker.settle_warm_hand_over({"job_try": 3}, payload)
    down = False
    assert await worker.settle_warm_hand_over({"job_try": 2}, payload) == "caller_back"


async def test_a_person_who_joined_is_never_touched(
    call: tuple[str, uuid.UUID], phone: list[httpx.Request]
) -> None:
    ref, call_id = call
    room = warm.room_name(call_id, 1)
    await warm.note_joined(room)
    for why in ("deadline", "person_gone", "caller_left"):
        payload = {"room": room, "ref": ref, "why": why}
        assert await worker.settle_warm_hand_over({}, payload) == "joined"
    assert phone == []
    assert not await warm.unanswered(room)


async def test_a_caller_who_left_lets_a_ringing_person_go_and_leaves_the_room(
    call: tuple[str, uuid.UUID], phone: list[httpx.Request]
) -> None:
    ref, call_id = call
    room = warm.room_name(call_id, 1)
    await warm.keep_person(room, "person-leg-1")
    payload = {"room": room, "ref": ref, "why": "caller_left"}
    assert await worker.settle_warm_hand_over({}, payload) == "person_let_go"
    assert _asked(phone) == [("DELETE", "/Call/person-leg-1/")]


async def test_a_person_leg_that_cannot_be_ended_still_brings_the_caller_back(
    call: tuple[str, uuid.UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    ref, call_id = call
    room = warm.room_name(call_id, 1)
    await warm.keep_person(room, "person-leg-1")
    sent: list[httpx.Request] = []

    def person_refused(request: httpx.Request) -> httpx.Response:
        if "/Call/" in request.url.path:
            return httpx.Response(400, json={"error": "cannot hang up"})
        return _accepts(request)

    line = _plivo(person_refused, sent)
    monkeypatch.setattr(worker, "carrier", lambda name: line)
    payload = {"room": room, "ref": ref, "why": "deadline"}
    assert await worker.settle_warm_hand_over({}, payload) == "caller_back"
    assert (sent[-1].method, sent[-1].url.path.split("/MATEST")[-1]) == (
        "DELETE",
        f"/MultiPartyCall/name_{room}/",
    )


@pytest.mark.parametrize(
    "payload", [{"room": "not-ours", "why": "deadline"}, {"room": "cv-" + "0" * 32 + "-1"}]
)
async def test_a_job_naming_nothing_of_ours_does_nothing(
    phone: list[httpx.Request], payload: dict[str, str]
) -> None:
    assert await worker.settle_warm_hand_over({}, payload) == "unknown"
    assert phone == []


# --- who is warm, and what they hear ---------------------------------------------------------


def test_only_the_businesses_an_operator_named_are_warm(monkeypatch: pytest.MonkeyPatch) -> None:
    chosen, other = uuid.uuid4(), uuid.uuid4()
    assert not warm.warm_for(chosen)
    monkeypatch.setattr(get_settings(), "warm_hand_over_tenant_ids", f"{chosen}, typo")
    assert warm.warm_for(chosen) and not warm.warm_for(other)


def test_room_names_are_ours_and_read_back() -> None:
    call_id = uuid.uuid4()
    assert warm.call_of_room(warm.room_name(call_id, 3)) == (call_id, 3)
    assert warm.call_of_room("someone-else") is None


async def test_a_room_made_on_a_clients_sub_account_is_ended_as_that_sub_account(
    call: tuple[str, uuid.UUID], monkeypatch: pytest.MonkeyPatch, queued: list[Any]
) -> None:
    """D-1126: a caller on a client's number is moved acting as its sub-account, so the room is
    that sub-account's and is ended as it."""
    ref, call_id = call
    sub = "SA2025RK4E639VJFZAMM"
    sent: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith(f"/Subaccount/{sub}/"):
            return httpx.Response(200, json={"auth_id": sub, "auth_token": "t", "enabled": True})
        return _accepts(request)

    main = _plivo(answer, sent)
    acting = await main.acting_as(sub)
    await plivo_mpc.put_through(
        acting,
        "caller-leg",
        ref=ref,
        call_id=call_id,
        to=STAFF,
        caller_id=OURS,
        number=1,
        whisper="words",
    )
    room = warm.room_name(call_id, 1)
    assert await warm.account(room) == sub
    sent.clear()
    monkeypatch.setattr(worker, "carrier", lambda name: main)
    payload = {"room": room, "ref": ref, "why": "deadline"}
    assert await worker.settle_warm_hand_over({}, payload) == "caller_back"
    ended = [r.url.path for r in sent if r.method == "DELETE"]
    assert ended == [
        f"/v1/Account/{sub}/Call/person-leg-1/",
        f"/v1/Account/{sub}/MultiPartyCall/name_{room}/",
    ]
