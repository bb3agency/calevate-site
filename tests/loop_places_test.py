"""Our call loop has two homes (D-1140): where the next call goes, Pipecat Cloud in our own server's
place, the one action that moves them, and the server's own word. What hosting costs is
`tests/loop_hosting_test.py`."""

from __future__ import annotations

import base64
import json
import time
import uuid
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, urlsplit
from xml.etree import ElementTree

import carrier_routes
import httpx
import pytest
import websockets
from apps.api.core.errors import ProblemError
from apps.api.core.redis import get_redis
from apps.api.core.settings import get_settings
from apps.api.db.session import untenanted_session
from apps.api.engine import loop_check, loop_health
from apps.api.engine.loop_check import CheckStep, check_place
from apps.api.engine.loop_health import LoopHealth, take_reading
from apps.api.engine.pipecat_cloud import uses_pipecat_cloud
from apps.api.main import app
from apps.api.ops import loop_place_routes
from apps.api.reliability import loop_reading, untaken_callers, voice_server
from apps.api.reliability.call_claims import read_claim
from apps.api.reliability.engine_intake_keys import engine_callback_secret
from apps.api.reliability.held_callers import HeldCaller
from apps.workers import voice_loop_watch, voice_server_watch
from main import app as voice_app
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from tests.call_fixtures import operator as make_operator
from tests.own_loop_fakes import (
    LOOP_SETTINGS,
    FakeCarrier,
    configured,
    plivo_holds_the_test_token,
    sign_as_plivo,
)
from whyb_shared.config import Settings
from whyb_shared.loop_places import (
    address_of,
    cloud_stands_in,
    pipecat_cloud_reachable,
    place_at,
    shared_build,
)
from whyb_shared.voice_session import SESSIONS_PATH

OWN = "wss://loop.example.test"
CLOUD = "wss://ap-south.api.pipecat.daily.co"
#: Our own server in use, Pipecat Cloud kept ready beside it.
BOTH: dict[str, Any] = {
    "engine": "pipecat",
    "voice_worker_runs_on": "own_server",
    "voice_worker_stream_url": OWN,
    "voice_worker_standby_url": CLOUD,
    "voice_worker_service_host": "whyb-voice-worker.whyb-voice",
    "pipecat_cloud_private_key": "pcc-test",
}
#: Production today: Pipecat Cloud in use, our server's address kept.
ON_CLOUD: dict[str, Any] = {
    **BOTH,
    "voice_worker_runs_on": "pipecat_cloud",
    "voice_worker_stream_url": CLOUD,
    "voice_worker_standby_url": OWN,
}
_UP = LoopHealth("running", calls=1, max_calls=20, api="ok")
_DOWN = LoopHealth("unreachable")
_FULL = LoopHealth("running", calls=20, max_calls=20, full=True, api="ok")


@pytest.fixture
def both() -> Iterator[None]:
    with configured(FakeCarrier(), **BOTH):
        yield


@pytest.fixture
def healths(monkeypatch: pytest.MonkeyPatch) -> dict[str, list[LoopHealth]]:
    """What each place answers, one answer per asking and the last from then on."""
    said: dict[str, list[LoopHealth]] = {"own_server": [_UP], "pipecat_cloud": [_UP]}

    async def read(cfg: Settings, place: str | None = None) -> LoopHealth:
        held = said[place or cfg.voice_worker_runs_on]
        return held.pop(0) if len(held) > 1 else held[0]

    monkeypatch.setattr(loop_health, "read_loop_health", read)
    monkeypatch.setattr(loop_health, "STAND_IN_AFTER_S", 0)
    return said


@pytest.fixture(autouse=True)
async def _no_reading() -> AsyncIterator[None]:
    keys = (loop_reading.KEY, voice_server.KEY)
    await get_redis().delete(*keys)
    yield
    await get_redis().delete(*keys)


def _cfg(**more: Any) -> Settings:
    return get_settings().model_copy(update={**LOOP_SETTINGS, **BOTH, **more})


# --- the two addresses ----------------------------------------------------------------------


def test_an_address_says_which_place_it_is() -> None:
    assert place_at(OWN) == "own_server" and place_at(CLOUD) == "pipecat_cloud"
    assert place_at(None) is None and place_at("not an address") is None


def test_the_kept_address_is_believed_only_when_it_is_of_the_other_kind() -> None:
    cfg = _cfg()
    assert (address_of(cfg, "own_server"), address_of(cfg, "pipecat_cloud")) == (OWN, CLOUD)
    # Two addresses of one kind would send a stand-in's calls back to the server that is down.
    assert address_of(_cfg(voice_worker_standby_url=OWN), "pipecat_cloud") is None
    assert address_of(_cfg(voice_worker_standby_url=None), "pipecat_cloud") is None


def test_the_stand_in_needs_everything_a_call_there_needs_and_only_covers_our_server() -> None:
    assert cloud_stands_in(_cfg())
    assert not cloud_stands_in(_cfg(voice_worker_stand_in=False))
    assert not cloud_stands_in(_cfg(voice_worker_service_host=""))
    assert not cloud_stands_in(_cfg(**ON_CLOUD))
    assert pipecat_cloud_reachable(_cfg(**ON_CLOUD))


def test_pipecat_cloud_is_asked_nothing_until_its_address_is_kept() -> None:
    assert uses_pipecat_cloud(_cfg()) and uses_pipecat_cloud(_cfg(**ON_CLOUD))
    assert not uses_pipecat_cloud(_cfg(voice_worker_standby_url=None))


def test_this_packages_name_is_short_and_settled() -> None:
    assert len(shared_build()) == 12 and shared_build() == shared_build()


# --- where the next call goes -----------------------------------------------------------------


@pytest.mark.parametrize("ours", [_DOWN, _FULL, LoopHealth("running", max_calls=9, api="refused")])
async def test_pipecat_cloud_takes_the_calls_our_server_does_not_and_gives_them_back(
    both: None, healths: dict[str, list[LoopHealth]], ours: LoopHealth
) -> None:
    healths["own_server"] = [ours]
    read = await take_reading(get_settings())
    assert (read.standing, read.place, read.stands_in) == ("takes_calls", "pipecat_cloud", True)
    kept = await loop_reading.kept_reading()
    assert loop_reading.place_for(get_settings(), kept) == "pipecat_cloud"
    healths["own_server"] = [_UP]
    back = await take_reading(get_settings())
    assert (back.place, back.stands_in) == ("own_server", False)


async def test_one_lost_request_sends_nobody_to_the_stand_in(
    both: None, healths: dict[str, list[LoopHealth]]
) -> None:
    healths["own_server"] = [_DOWN, _UP]
    assert (await take_reading(get_settings())).place == "own_server"


async def test_with_neither_taking_calls_the_caller_gets_the_backup_phone_as_before(
    both: None, healths: dict[str, list[LoopHealth]]
) -> None:
    healths["own_server"] = [_FULL]
    healths["pipecat_cloud"] = [LoopHealth("stopping")]
    read = await take_reading(get_settings())
    assert (read.standing, read.place) == ("full", "own_server")


async def test_nothing_changes_while_the_loop_runs_on_pipecat_cloud(
    healths: dict[str, list[LoopHealth]],
) -> None:
    healths["pipecat_cloud"] = [_DOWN]
    with configured(FakeCarrier(), **ON_CLOUD):
        read = await take_reading(get_settings())
    assert (read.standing, read.place, read.stands_in) == ("down", "pipecat_cloud", False)


def test_a_stand_in_from_before_it_was_switched_off_is_not_followed() -> None:
    old = loop_reading.LoopReading("takes_calls", place="pipecat_cloud", stands_in=True)
    assert loop_reading.place_for(_cfg(voice_worker_stand_in=False), old) == "own_server"


# --- a ringing phone ----------------------------------------------------------------------------


@pytest.fixture
async def hooks(both: None, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[httpx.AsyncClient]:
    monkeypatch.setattr(carrier_routes, "plivo_tokens", plivo_holds_the_test_token)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=voice_app),
        base_url="http://hooks",
        event_hooks={"request": [sign_as_plivo]},
    ) as client:
        yield client


def _asks(path: str, **query: str) -> str:
    key = {"callback_key": engine_callback_secret("pipecat"), **query}
    return f"/hooks/v1/carrier/{path}?{httpx.QueryParams(key)}"


def _ringing(call: str) -> dict[str, str]:
    return {"CallUUID": call, "From": "919876500011", "To": "918000000001", "CallStatus": "ringing"}


def _streams_to(document: str) -> str:
    return ElementTree.fromstring(document).findtext("Stream") or ""


def _then(document: str) -> str:
    return str(ElementTree.fromstring(document).findtext("Redirect")).split("example.test")[-1]


async def _stood_in() -> None:
    await loop_reading.keep_reading(
        loop_reading.LoopReading(
            "takes_calls", taken_at=time.time(), place="pipecat_cloud", stands_in=True
        )
    )


async def test_a_caller_is_streamed_to_the_stand_in_with_the_same_claim(
    hooks: httpx.AsyncClient,
) -> None:
    await _stood_in()
    said = (await hooks.post(_asks("plivo/answer"), data=_ringing("in-1"))).text
    address = urlsplit(_streams_to(said))
    assert f"{address.scheme}://{address.netloc}" == CLOUD
    assert address.path == "/ws/generic/whyb-voice-worker.whyb-voice"
    body = json.loads(base64.b64decode(parse_qs(address.query)["body"][0]))
    claim = read_claim(body["c"], body["s"])
    assert claim is not None and claim.carrier_call_id == "in-1"


async def _never_had(_call_id: str) -> bool:
    return False


async def test_a_caller_our_server_never_took_goes_to_the_stand_in_before_any_reading_says_so(
    hooks: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(carrier_routes, "loop_has_had", _never_had)
    call = f"in-{uuid.uuid4()}"
    first = (await hooks.post(_asks("plivo/answer"), data=_ringing(call))).text
    assert _streams_to(first).startswith(OWN)
    # The stream closed at once: our server had died and no reading knew it yet.
    second = (await hooks.post(_then(first), data=_ringing(call))).text
    assert _streams_to(second).startswith(CLOUD)
    # The stand-in did not take them either: they are not sent round again.
    third = (await hooks.post(_then(second), data=_ringing(call))).text
    assert _streams_to(third) == ""


@pytest.mark.parametrize("why", ["refused", "had", "unknown"])
async def test_nobody_is_sent_on_who_was_refused_or_whose_call_may_be_finished(
    hooks: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, why: str
) -> None:
    """A refused caller would wait in silence to be refused again, and one the agent said goodbye
    to would be connected to it once more."""

    async def had(_call_id: str) -> bool:
        if why == "unknown":
            raise RuntimeError("no database")
        return why == "had"

    monkeypatch.setattr(carrier_routes, "loop_has_had", had)
    call = f"in-{uuid.uuid4()}"
    if why == "refused":
        await untaken_callers.note_refused(call)
    first = (await hooks.post(_asks("plivo/answer"), data=_ringing(call))).text
    over = (await hooks.post(_then(first), data=_ringing(call))).text
    assert _streams_to(over) == ""


async def test_somebody_we_rang_goes_to_the_stand_in_too_and_is_let_go_after_it(
    hooks: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(carrier_routes, "loop_has_had", _never_had)
    ref, call = f"pipecat:{uuid.uuid4()}:{uuid.uuid4()}", f"out-{uuid.uuid4()}"
    first = (await hooks.post(_asks("plivo/answer", ref=ref), data=_ringing(call))).text
    second = (await hooks.post(_then(first), data=_ringing(call))).text
    assert _streams_to(second).startswith(CLOUD)
    third = (await hooks.post(_then(second), data=_ringing(call))).text
    assert [part.tag for part in ElementTree.fromstring(third)] == ["Hangup"]
    await untaken_callers.note_refused(call)
    refused = (await hooks.post(_then(first), data=_ringing(call))).text
    assert [part.tag for part in ElementTree.fromstring(refused)] == ["Hangup"]


async def test_a_stand_in_whose_address_cannot_be_written_leaves_the_caller_as_before(
    hooks: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(carrier_routes, "loop_has_had", _never_had)
    call = f"in-{uuid.uuid4()}"
    first = (await hooks.post(_asks("plivo/answer"), data=_ringing(call))).text

    def nowhere(*_a: Any, **_kw: Any) -> str:
        raise ProblemError(kind="dependency", code="x", title="x", detail="x")

    monkeypatch.setattr(carrier_routes, "stream_address", nowhere)
    over = (await hooks.post(_then(first), data=_ringing(call))).text
    assert _streams_to(over) == "" and "<Hangup/>" in over


async def test_a_lost_caller_is_given_to_the_stand_in_when_our_server_does_not_come_back(
    hooks: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    ref, call = f"pipecat:{uuid.uuid4()}:{uuid.uuid4()}", f"in-{uuid.uuid4()}"

    async def lost(_call_id: str) -> HeldCaller:
        return HeldCaller(ref, again=True)

    first = (await hooks.post(_asks("plivo/answer"), data=_ringing(call))).text
    monkeypatch.setattr(carrier_routes, "held", lost)
    second = (await hooks.post(_then(first), data=_ringing(call))).text
    assert _streams_to(second).startswith(OWN)
    third = (await hooks.post(_then(second), data=_ringing(call))).text
    assert _streams_to(third).startswith(CLOUD)


async def test_a_refusal_that_cannot_be_kept_or_read_is_not_taken_for_room_elsewhere(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _Gone:
        async def set(self, *_a: Any, **_kw: Any) -> None:
            raise ConnectionError("redis")

        async def exists(self, _key: str) -> int:
            raise ConnectionError("redis")

    monkeypatch.setattr(untaken_callers, "get_redis", lambda: _Gone())
    await untaken_callers.note_refused("in-9")
    assert await untaken_callers.was_refused("in-9") is True


# --- the one alarm -------------------------------------------------------------------------


async def test_a_covered_outage_is_one_alarm_of_its_own_and_closes_by_itself(
    both: None, healths: dict[str, list[LoopHealth]], monkeypatch: pytest.MonkeyPatch
) -> None:
    raised: list[str] = []
    closed: list[str] = []
    monkeypatch.setattr(voice_loop_watch, "SECOND_LOOK_S", 0)
    monkeypatch.setattr(voice_loop_watch, "read_loop_health", loop_health.read_loop_health)
    monkeypatch.setattr(voice_loop_watch, "alert", lambda _s, code, **_: raised.append(code))
    monkeypatch.setattr(voice_loop_watch, "resolve_alert", lambda _s, code: closed.append(code))
    healths["own_server"] = [_DOWN]
    await _stood_in()
    assert await voice_loop_watch.watch_voice_loop({}) == "stood_in"
    assert raised == ["voice_loop_stood_in"]
    # The stand-in is not taking them: callers are lost, which is the other alarm.
    await get_redis().delete(loop_reading.KEY)
    assert await voice_loop_watch.watch_voice_loop({}) == "down"
    healths["own_server"] = [_UP]
    assert await voice_loop_watch.watch_voice_loop({}) == "ok"
    assert raised[1:] == ["voice_loop_down"] and closed == ["voice_loop_stood_in"]


# --- would a call be taken there ---------------------------------------------------------------


class _Loop:
    """A loop's door: it asks our API about the call it is sent, as the real one does."""

    def __init__(self) -> None:
        self.secret = str(LOOP_SETTINGS["voice_worker_api_token"])
        self.place = "own_server"
        self.build = shared_build()
        self.strip_signature = False

    async def __call__(self, socket: Any) -> None:
        start = json.loads(await socket.recv())["start"]
        query = urlsplit(socket.request.path).query
        body = json.loads(base64.b64decode(parse_qs(query)["body"][0]))
        sent = socket.request.headers
        asked: dict[str, Any] = {
            "carrier": "plivo",
            "carrier_call_id": start["callId"],
            "claim": body["c"],
            "signature": body["s"],
            "place": self.place,
            "build": self.build,
        }
        if self.place == "own_server":
            asked["carrier_signature"] = {
                "query": query,
                "nonce": sent["X-Plivo-Signature-V3-Nonce"],
                "signature": "" if self.strip_signature else sent["X-Plivo-Signature-V3"],
            }
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://api"
        ) as api:
            await api.post(
                f"{SESSIONS_PATH}/open",
                json=asked,
                headers={"Authorization": f"Bearer {self.secret}"},
            )
        await socket.close()


@pytest.fixture
async def door(
    both: None, healths: dict[str, list[LoopHealth]], monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[_Loop]:
    """The loop behind either address, reached over a real socket."""
    monkeypatch.setattr(loop_check, "read_loop_health", loop_health.read_loop_health)
    monkeypatch.setattr(loop_check, "WAIT_S", {"own_server": 3.0, "pipecat_cloud": 3.0})
    loop = _Loop()
    async with websockets.serve(loop, "127.0.0.1", 0) as server:
        port = next(iter(server.sockets)).getsockname()[1]
        connect = websockets.connect

        def here(url: str, **kwargs: Any) -> Any:
            at = urlsplit(url)
            return connect(f"ws://127.0.0.1:{port}{at.path}?{at.query}", **kwargs)

        monkeypatch.setattr(loop_check, "connect", here)
        yield loop


def _failed(steps: list[CheckStep]) -> list[str]:
    return [step.step for step in steps if not step.ok]


async def test_a_signed_call_nobody_is_on_is_let_in_at_both_places(door: _Loop) -> None:
    steps = await check_place(get_settings(), "own_server")
    assert [step.step for step in steps] == [
        "address",
        "answers",
        "opens",
        "secret",
        "signature",
        "version",
    ]
    assert _failed(steps) == []
    door.place = "pipecat_cloud"
    assert _failed(await check_place(get_settings(), "pipecat_cloud")) == []


async def test_each_thing_that_is_wrong_is_named_and_the_first_stops_the_rest(
    door: _Loop, healths: dict[str, list[LoopHealth]]
) -> None:
    cfg = get_settings()
    door.build = "older"
    assert _failed(await check_place(cfg, "own_server")) == ["version"]
    door.strip_signature = True
    assert _failed(await check_place(cfg, "own_server")) == ["signature"]
    door.secret = "x" * 40
    assert _failed(await check_place(cfg, "own_server")) == ["secret"]
    healths["own_server"] = [LoopHealth("running", api="refused")]
    assert _failed(await check_place(cfg, "own_server")) == ["secret"]
    for state in ("unreachable", "stopping", "hosted", "absent"):
        healths["own_server"] = [LoopHealth(state)]  # type: ignore[arg-type]
        assert _failed(await check_place(cfg, "own_server")) == ["answers"]


@pytest.mark.parametrize(
    "over",
    [
        {"voice_worker_standby_url": None},
        {"plivo_auth_token": ""},
        {"voice_worker_service_host": ""},
    ],
)
async def test_what_is_not_saved_is_said_before_anything_is_asked(
    both: None, over: dict[str, Any]
) -> None:
    cfg = get_settings().model_copy(update=over)
    assert _failed(await check_place(cfg, "pipecat_cloud")) == ["address"]


async def test_a_stream_that_does_not_open_is_not_called_a_wrong_secret(
    door: _Loop, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refused(*_a: Any, **_kw: Any) -> Any:
        raise OSError("no route")

    monkeypatch.setattr(loop_check, "connect", refused)
    assert _failed(await check_place(get_settings(), "own_server")) == ["opens"]


async def test_our_api_refusing_the_call_for_another_reason_is_said(
    door: _Loop, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def seen(_call_id: str) -> Any:
        return loop_check._Seen("claim_not_ours", "own_server", shared_build())

    monkeypatch.setattr(loop_check, "_seen", seen)
    steps = await check_place(get_settings(), "own_server")
    assert _failed(steps) == ["signature"] and "claim_not_ours" in steps[-1].said


# --- moving the calls ----------------------------------------------------------------------


_KEYS = ("voice_worker_stream_url", "voice_worker_standby_url", "voice_worker_runs_on")


async def _forget() -> None:
    owner = create_async_engine(str(Settings().alembic_database_url))
    try:
        async with owner.begin() as conn:
            await conn.execute(
                text("DELETE FROM platform_settings WHERE key = ANY(:k)"), {"k": list(_KEYS)}
            )
    finally:
        await owner.dispose()


@pytest.fixture
async def console(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[httpx.AsyncClient]:
    actor = await make_operator()

    async def all_well(_cfg: Settings, _place: str) -> list[CheckStep]:
        return [CheckStep("address", True, "Saved.")]

    monkeypatch.setattr(loop_place_routes, "check_place", all_well)
    monkeypatch.setattr(loop_place_routes, "propagate", lambda: None)
    await _forget()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://api",
        headers={"Authorization": f"Bearer dev:admin:{actor}"},
    ) as client:
        yield client
    await _forget()


async def _hold(**over: str) -> None:
    """What the console has saved while calls run on Pipecat Cloud."""
    actor = await make_operator()
    async with untenanted_session() as session:
        for key in _KEYS:
            await session.execute(
                text(
                    "INSERT INTO platform_settings (key, value, updated_by, note) "
                    "VALUES (:k, CAST(:v AS jsonb), :by, 'loop-places-test')"
                ),
                {"k": key, "v": json.dumps(over.get(key, ON_CLOUD[key])), "by": actor},
            )


async def _held() -> dict[str, Any]:
    async with untenanted_session() as session:
        rows = await session.execute(
            text("SELECT key, value FROM platform_settings WHERE key = ANY(:k)"), {"k": list(_KEYS)}
        )
        return {str(key): value for key, value in rows.all()}


async def _move(console: httpx.AsyncClient, to: str, **more: Any) -> httpx.Response:
    said = more.pop("confirm", to)
    return await console.post(
        "/v1/ops/loop-place",
        json={"place": to, "reason": "going live", **more},
        headers={"X-Confirm-Action": f"move_call_loop:{said}"},
    )


async def test_one_action_moves_new_calls_there_and_back(console: httpx.AsyncClient) -> None:
    await _hold()
    with configured(FakeCarrier(), **ON_CLOUD):
        said = await _move(console, "own_server")
    assert said.status_code == 200, said.text
    assert said.json()["runs_on"] == "own_server" and said.json()["stand_in_ready"]
    assert await _held() == {key: BOTH[key] for key in _KEYS}
    with configured(FakeCarrier(), **BOTH):
        back = await _move(console, "pipecat_cloud")
    assert back.status_code == 200, back.text
    assert await _held() == {key: ON_CLOUD[key] for key in _KEYS}


async def test_a_move_is_confirmed_checked_and_never_half_made(
    console: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _hold()
    steps = [CheckStep("address", True, "Saved."), CheckStep("version", False, "An older version.")]

    async def found(_cfg: Settings, _place: str) -> list[CheckStep]:
        return steps

    with configured(FakeCarrier(), **ON_CLOUD):
        assert (await _move(console, "own_server", confirm="pipecat_cloud")).status_code >= 400
        there = await _move(console, "pipecat_cloud")
        assert there.json()["type"].endswith("loop_already_there")
        monkeypatch.setattr(loop_place_routes, "check_place", found)
        assert (await _move(console, "own_server")).json()["type"].endswith("loop_place_not_ready")
        steps[1] = CheckStep("signature", False, "Plivo's signature did not arrive whole.")
        broken = (await _move(console, "own_server", despite_version=True)).json()
        assert broken["type"].endswith("loop_place_not_ready") and "signature" in broken["detail"]
        assert await _held() == {key: ON_CLOUD[key] for key in _KEYS}
        steps[1] = CheckStep("version", False, "An older version.")
        assert (await _move(console, "own_server", despite_version=True)).status_code == 200


async def test_settings_changed_during_the_check_are_not_undone_by_the_move(
    console: httpx.AsyncClient,
) -> None:
    await _hold(voice_worker_standby_url=f"{OWN}/2")
    with configured(FakeCarrier(), **ON_CLOUD):
        said = await _move(console, "own_server")
    assert said.status_code == 409 and said.json()["type"].endswith("loop_place_changed")


async def test_the_page_says_where_calls_go_now_and_a_check_changes_nothing(
    console: httpx.AsyncClient,
) -> None:
    await voice_server.keep_report(
        voice_server.ServerReport(
            disk_percent=31, steal_percent=2, memory_free_mb=5000, cpus=2, version="abc123"
        )
    )
    await _stood_in()
    with configured(FakeCarrier(), **BOTH):
        said = (await console.get("/v1/ops/loop-place")).json()
        checked = (
            await console.post("/v1/ops/loop-place/check", json={"place": "pipecat_cloud"})
        ).json()
    assert (said["runs_on"], said["next_call"]) == ("own_server", "pipecat_cloud")
    assert said["server"]["version"] == "abc123" and said["server"]["disk_percent"] == 31
    assert [place["set_up"] for place in said["places"]] == [True, True]
    assert [row["minutes"] for row in said["hosting"]["at"][1:]] == [500, 1000, 3000, 10000]
    assert checked["ok"] and checked["place"] == "pipecat_cloud"
    assert await _held() == {}


# --- the server's own word ------------------------------------------------------------------------


async def test_the_server_reports_with_the_loops_secret_and_nobody_else_does(both: None) -> None:
    told = {"disk_percent": 40, "steal_percent": 1, "memory_free_mb": 900, "cpus": 2, "new": 1}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://api"
    ) as api:
        stranger = await api.post(f"{SESSIONS_PATH}/server", json=told)
        secret = {"Authorization": f"Bearer {LOOP_SETTINGS['voice_worker_api_token']}"}
        ours = await api.post(f"{SESSIONS_PATH}/server", json=told, headers=secret)
    assert (stranger.status_code, ours.status_code) == (401, 200)
    held = await voice_server.kept_report()
    assert held is not None and held.disk_percent == 40 and held.age_s() < 60


async def _watch(*, told_at: float | None = None, **report: Any) -> str:
    told = {"disk_percent": 10, "steal_percent": 0, "memory_free_mb": 900, "cpus": 2, **report}
    held = voice_server.ServerReport(told_at=told_at or time.time(), **told)
    await get_redis().set(voice_server.KEY, held.model_dump_json())
    return await voice_server_watch.watch_voice_server({})


async def test_a_server_in_trouble_is_alarmed_before_a_caller_hears_it(
    both: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    raised: list[str] = []
    monkeypatch.setattr(voice_server_watch, "alert", lambda _s, code, **_: raised.append(code))
    monkeypatch.setattr(voice_server_watch, "resolve_alert", lambda _s, _c: None)
    assert await voice_server_watch.watch_voice_server({}) == "never_reported"
    assert await _watch() == "ok"
    soon = datetime.now(UTC) + timedelta(days=3)
    await _watch(disk_percent=91, steal_percent=30, certificate_until=soon)
    assert raised == ["voice_server_disk", "voice_server_steal", "voice_server_certificate"]
    raised.clear()
    long_ago = time.time() - voice_server_watch.SILENT_AFTER_S - 5
    assert await _watch(told_at=long_ago) == "voice_server_silent"
    with configured(FakeCarrier(), **ON_CLOUD):
        # Prepared and carrying nothing: its silence and its neighbours matter to nobody yet.
        assert await _watch(told_at=long_ago) == "ok"
        assert await _watch(steal_percent=30) == "ok"
        assert await _watch(disk_percent=91) == "voice_server_disk"
    assert raised == ["voice_server_silent", "voice_server_disk"]


async def test_a_report_that_cannot_be_read_is_none(monkeypatch: pytest.MonkeyPatch) -> None:
    await get_redis().set(voice_server.KEY, '{"disk_percent": 400}')
    assert await voice_server.kept_report() is None

    class _Gone:
        async def get(self, _key: str) -> str:
            raise ConnectionError("redis")

    monkeypatch.setattr(voice_server, "get_redis", lambda: _Gone())
    assert await voice_server.kept_report() is None
