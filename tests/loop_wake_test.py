"""Our call loop on Pipecat Cloud with no copy ready: nobody is rung into silence.

FAILS IF: a dial goes out before a copy has woken for it, or is refused in a way that spends an
attempt; one that could not wait leaves nothing starting for the next; people rung together share
one copy; a loop on our own server is ever knocked for; or the console calls a loop ready that
could not take a call.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
import pytest_asyncio
from apps.api.agents.service import dial_was_not_placed
from apps.api.core.errors import ProblemError
from apps.api.core.redis import get_redis
from apps.api.core.settings import get_settings
from apps.api.db.session import untenanted_session
from apps.api.engine import loop_health, loop_wake, pipecat
from apps.api.main import app
from apps.api.ops import call_service_routes
from apps.api.reliability import loop_reading
from apps.api.reliability.loop_reading import LoopReading
from apps.workers import voice_loop_watch
from apps.workers.loop_wake import wake_call_loop
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from tests.first_run_test import _owner, _tenant
from tests.own_loop_fakes import FakeCarrier, configured
from tests.pipecat_cloud_test import AGENT, HOSTED, Cloud, _admin, _agent, _bearer, _sessions
from tests.pipecat_cloud_test import cloud as cloud
from websockets.asyncio.server import Server, ServerConnection, serve

_KEYS = (
    loop_wake._AWAKE_KEY,
    loop_wake._WAKING_KEY,
    loop_wake._RINGING_KEY,
    loop_reading.KEY,
    loop_wake._STAND_IN_KEY,
)


@dataclass
class Gateway:
    """Pipecat Cloud's door: a session waits for its copy, and a full pool is closed with 1011."""

    starts_in_s: float = 0.0
    says: list[dict[str, Any]] = field(
        default_factory=lambda: [{"event": "awake", "ours": True}, {"event": "api", "said": "ok"}]
    )
    closes: tuple[int, str] | None = None
    knocks: int = 0
    together: int = 0
    _now: int = 0

    async def __call__(self, socket: ServerConnection) -> None:
        self.knocks += 1
        self._now += 1
        self.together = max(self.together, self._now)
        try:
            await asyncio.sleep(self.starts_in_s)
            for message in self.says:
                await socket.send(json.dumps(message))
            if self.closes is not None:
                await socket.close(*self.closes)
            await socket.wait_closed()
        finally:
            self._now -= 1


@pytest.fixture
def hosted(cloud: Cloud) -> Iterator[Cloud]:
    with configured(FakeCarrier(), engine="pipecat", voice_worker_api_token="t" * 32, **HOSTED):
        yield cloud


@pytest_asyncio.fixture
async def gateway(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Gateway]:
    door = Gateway()
    await get_redis().delete(*_KEYS)
    server: Server
    async with serve(door, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        monkeypatch.setattr(loop_wake, "knock_address", lambda cfg: f"ws://127.0.0.1:{port}/")
        yield door
        for waking in list(loop_wake._WAKINGS):
            waking.cancel()
    await get_redis().delete(*_KEYS)


def _cold(**more: Any) -> LoopReading:
    return LoopReading("takes_calls", **{"max_calls": 10, "free": 0, **more})


def _waits(seconds: int) -> Any:
    return get_settings().model_copy(update={"own_loop_wake_wait_seconds": seconds})


# --- how cold it is -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "up,active,free", [(0, 0, 0), (1, 0, 1), (3, 3, 0), (4, 1, 3), (1, 2, 0), (None, 0, None)]
)
async def test_a_pool_is_cold_when_no_copy_is_up_without_a_call(
    hosted: Cloud, up: int | None, active: int, free: int | None
) -> None:
    revision = {"phase": "Active"} | ({} if up is None else {"readyReplicas": up})
    hosted.answers[f"GET /v1/agents/{AGENT}"] = _agent(currentRevision=revision)
    hosted.answers[f"GET /v1/agents/{AGENT}/sessions"] = _sessions(active)
    await get_redis().delete(loop_reading.KEY)
    reading = await loop_health.take_reading(get_settings())
    assert (reading.standing, reading.free) == ("takes_calls", free)
    kept = await loop_reading.kept_reading()
    assert kept is not None and kept.free == free


async def test_a_reading_kept_by_the_release_before_is_read() -> None:
    held = {"standing": "takes_calls", "calls": 1, "max_calls": 5, "taken_at": 1.0}
    await get_redis().set(loop_reading.KEY, json.dumps(held), ex=30)
    kept = await loop_reading.kept_reading()
    assert kept is not None and (kept.calls, kept.free) == (1, None)


async def test_one_failed_answer_of_theirs_changes_nothing(hosted: Cloud, gateway: Gateway) -> None:
    """Their control plane answers 502 now and then (seen 19 Dec 2026), and says nothing of the loop
    by it."""
    pipecat.loop_reading = loop_health.loop_reading
    hosted.answers[f"GET /v1/agents/{AGENT}"] = _agent(
        currentRevision={"phase": "Active", "readyReplicas": 0}
    )
    hosted.answers[f"GET /v1/agents/{AGENT}/sessions"] = _sessions(0)
    before = await loop_health.take_reading(get_settings())
    hosted.answers[f"GET /v1/agents/{AGENT}"] = httpx.Response(502)
    # What was known a moment ago still is: the pool is cold, and a dial still wakes it.
    assert await loop_health.take_reading(get_settings()) == before
    await pipecat._refuse_without_a_loop("pipecat:a:b")
    assert gateway.knocks == 1
    # With nothing known, the call goes out at once.
    await get_redis().delete(*_KEYS)
    began = asyncio.get_running_loop().time()
    await pipecat._refuse_without_a_loop("pipecat:a:c")
    assert asyncio.get_running_loop().time() - began < 2
    assert gateway.knocks == 1


async def test_their_api_hanging_holds_no_dial_up(
    hosted: Cloud, gateway: Gateway, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def never(self: Any, agent: str) -> Any:
        await asyncio.sleep(60)

    monkeypatch.setattr("apps.api.engine.pipecat_cloud.PipecatCloud.get_service", never)
    monkeypatch.setattr(loop_health, "TIMEOUT_S", 0.1)
    reading = await loop_health.take_reading(get_settings())
    assert (reading.standing, reading.free) == ("takes_calls", None)


async def test_their_api_failing_is_not_our_loop_failing(hosted: Cloud) -> None:
    """Counted under our engine's name, a few minutes of it would open an outage
    (`workers/healer`) and send every caller to the business's own phone."""
    count = text(
        "SELECT COALESCE(sum(server_errors), 0) FROM platform_engine_health WHERE engine = :e"
    )

    async def counted() -> tuple[int, int]:
        async with untenanted_session() as session:
            ours = await session.scalar(count, {"e": "pipecat"})
            theirs = await session.scalar(count, {"e": "pipecat_cloud"})
        return int(ours or 0), int(theirs or 0)

    hosted.answers[f"GET /v1/agents/{AGENT}"] = httpx.Response(502)
    before = await counted()
    assert (await loop_health.read_hosted_health(get_settings())).state == "hosted"
    after = await counted()
    assert (after[0] - before[0], after[1] - before[1]) == (0, 1)


# --- a dial ---------------------------------------------------------------------------------------


async def test_a_dial_waits_for_a_copy_and_the_next_one_finds_it_awake(
    hosted: Cloud, gateway: Gateway
) -> None:
    gateway.starts_in_s = 0.3
    await loop_wake.before_a_dial(_waits(20), _cold(), "one")
    assert gateway.knocks == 1
    awake = await loop_wake.kept_awake()
    assert awake is not None and awake.copies == 1
    await get_redis().delete(loop_wake._RINGING_KEY)
    await loop_wake.before_a_dial(_waits(20), _cold(), "two")
    assert gateway.knocks == 1
    # The copy is on a call by now, and somebody else is to be rung.
    await get_redis().delete(loop_wake._RINGING_KEY)
    await loop_wake.before_a_dial(_waits(20), _cold(calls=1), "three")
    assert gateway.knocks == 2


async def test_people_rung_together_each_have_a_copy(hosted: Cloud, gateway: Gateway) -> None:
    for ref in ("one", "two"):
        await loop_wake.before_a_dial(_waits(20), _cold(free=2), ref)
    assert gateway.knocks == 0
    gateway.starts_in_s = 0.2
    await loop_wake.before_a_dial(_waits(20), _cold(free=2), "three")
    assert (gateway.knocks, gateway.together) == (3, 3)


async def test_no_more_copies_are_asked_for_than_the_pool_may_hold(
    hosted: Cloud, gateway: Gateway
) -> None:
    for number in range(6):
        await loop_wake._ringing(f"ring-{number}", 60)
    await loop_wake.before_a_dial(_waits(20), _cold(max_calls=5, calls=3), "last")
    assert gateway.knocks == 2


async def test_a_dial_that_cannot_wait_is_put_off_and_its_copy_goes_on_starting(
    hosted: Cloud, gateway: Gateway
) -> None:
    gateway.starts_in_s = 1.5
    with pytest.raises(ProblemError) as off:
        await loop_wake.before_a_dial(_waits(1), _cold(), "one")
    assert dial_was_not_placed(off.value) and off.value.code == "carrier_lines_busy"
    assert "starting" in off.value.title
    # A second dial does not wait the same second again: that waking has had its time.
    began = asyncio.get_running_loop().time()
    with pytest.raises(ProblemError):
        await loop_wake.before_a_dial(_waits(1), _cold(), "two")
    assert asyncio.get_running_loop().time() - began < 0.5
    assert gateway.knocks == 1
    await asyncio.wait(set(loop_wake._WAKINGS), timeout=5)
    await loop_wake.before_a_dial(_waits(1), _cold(), "one")
    assert gateway.knocks == 1


async def test_a_loop_that_will_not_wake_has_nobody_rung(hosted: Cloud, gateway: Gateway) -> None:
    gateway.says, gateway.closes = [], (1013, "Service temporarily unavailable")
    with pytest.raises(ProblemError) as off:
        await loop_wake.before_a_dial(_waits(20), _cold(), "one")
    assert dial_was_not_placed(off.value)
    assert await get_redis().zcard(loop_wake._RINGING_KEY) == 0


@pytest.mark.parametrize(
    "says",
    [
        [{"event": "awake", "ours": False}],
        [{"event": "awake", "ours": True}, {"event": "api", "said": "refused"}],
        [{"event": "awake", "ours": True}, {"event": "api", "said": "unreachable"}],
    ],
)
async def test_a_loop_awake_that_could_open_no_call_has_nobody_rung(
    hosted: Cloud, gateway: Gateway, says: list[dict[str, Any]]
) -> None:
    gateway.says = says
    with pytest.raises(ProblemError):
        await loop_wake.before_a_dial(_waits(20), _cold(), "one")
    assert gateway.knocks == 1
    assert await loop_wake.kept_awake() is None


@pytest.mark.parametrize("cfg,free", [(0, 0), (20, None)])
async def test_nothing_is_started_where_nothing_has_to_be(
    gateway: Gateway, cfg: int, free: int | None
) -> None:
    """Switched off, and on our own server, whose reading names no copies."""
    await loop_wake.before_a_dial(_waits(cfg), _cold(free=free), "one")
    assert gateway.knocks == 0


async def test_a_redis_that_is_away_stops_no_call(
    gateway: Gateway, monkeypatch: pytest.MonkeyPatch
) -> None:
    from redis.exceptions import ConnectionError as Away

    async def away(ref: str, for_s: int) -> int:
        raise Away("gone")

    monkeypatch.setattr(loop_wake, "_ringing", away)
    await loop_wake.before_a_dial(_waits(20), _cold(), "one")
    assert gateway.knocks == 0


async def test_the_dial_gate_asks_for_a_copy(hosted: Cloud, gateway: Gateway) -> None:
    hosted.answers[f"GET /v1/agents/{AGENT}"] = _agent(
        currentRevision={"phase": "Active", "readyReplicas": 0}
    )
    hosted.answers[f"GET /v1/agents/{AGENT}/sessions"] = _sessions(0)
    pipecat.loop_reading = loop_health.loop_reading
    await pipecat._refuse_without_a_loop("pipecat:a:b")
    assert gateway.knocks == 1


# --- standing in for our own server ---------------------------------------------------------------


def _stood_in(**more: Any) -> LoopReading:
    return _cold(**{"place": "pipecat_cloud", "stands_in": True, **more})


async def test_the_stand_in_is_woken_at_once_and_no_oftener_than_its_rest(
    hosted: Cloud, gateway: Gateway
) -> None:
    assert await loop_wake.keep_the_stand_in_awake(get_settings(), _stood_in())
    # Every ten seconds the watch reads the same.
    for _ in range(5):
        assert not await loop_wake.keep_the_stand_in_awake(get_settings(), _stood_in())
    await asyncio.wait(set(loop_wake._WAKINGS), timeout=5)
    assert gateway.knocks == 1
    assert 0 < await get_redis().ttl(loop_wake._STAND_IN_KEY) <= loop_wake.AWAKE_FOR_S < 300
    # Its rest is nearly over and our server is still away: again, though the copy is still there.
    await get_redis().delete(loop_wake._STAND_IN_KEY)
    assert await loop_wake.keep_the_stand_in_awake(get_settings(), _stood_in(free=1))
    await asyncio.wait(set(loop_wake._WAKINGS), timeout=5)
    assert gateway.knocks == 2


async def test_a_stand_in_that_will_not_wake_is_not_hammered(
    hosted: Cloud, gateway: Gateway
) -> None:
    gateway.says, gateway.closes = [], (1013, "Service temporarily unavailable")
    for _ in range(5):
        await loop_wake.keep_the_stand_in_awake(get_settings(), _stood_in())
        await asyncio.sleep(0.05)
    assert gateway.knocks == 1


@pytest.mark.parametrize(
    "reading",
    [
        _cold(),
        LoopReading("takes_calls", calls=1, max_calls=10),
        LoopReading("down", stands_in=True),
    ],
)
async def test_nothing_is_woken_while_nothing_stands_in(
    gateway: Gateway, reading: LoopReading
) -> None:
    assert not await loop_wake.keep_the_stand_in_awake(get_settings(), reading)
    assert gateway.knocks == 0


@pytest.mark.parametrize("health", ["unreachable", "stopping", "full"])
async def test_the_watch_wakes_it_whatever_took_our_server_away(
    cloud: Cloud, gateway: Gateway, monkeypatch: pytest.MonkeyPatch, health: str
) -> None:
    ours = (
        loop_health.LoopHealth("running", calls=10, max_calls=10, full=True, api="ok")
        if health == "full"
        else loop_health.LoopHealth(health)  # type: ignore[arg-type]
    )
    real = loop_health.read_loop_health

    async def read(cfg: Any, place: Any = None) -> loop_health.LoopHealth:
        return await real(cfg, place) if place == "pipecat_cloud" else ours

    monkeypatch.setattr(loop_health, "read_loop_health", read)
    monkeypatch.setattr(loop_health, "STAND_IN_AFTER_S", 0)
    beside = {
        **HOSTED,
        "voice_worker_runs_on": "own_server",
        "voice_worker_stream_url": "wss://voice.example.test",
        "voice_worker_standby_url": HOSTED["voice_worker_stream_url"],
    }
    with configured(FakeCarrier(), engine="pipecat", **beside):
        assert await voice_loop_watch.read_voice_loop({}) == "takes_calls"
        await asyncio.wait(set(loop_wake._WAKINGS), timeout=5)
    assert gateway.knocks == 1


# --- the knock -----------------------------------------------------------------------------------


def test_the_knock_goes_to_the_address_a_call_does(hosted: Cloud) -> None:
    address = loop_wake.knock_address(get_settings())
    assert address.startswith(f"wss://ap-south.api.pipecat.daily.co/ws/generic/{AGENT}.org-1?body=")
    assert "t" * 32 not in address


_AWAKE = {"event": "awake", "ours": True}


@pytest.mark.parametrize(
    "says,closes,verdict,our_api",
    [
        ([_AWAKE, {"event": "api", "said": "ok"}], None, "ready", "ok"),
        ([_AWAKE, {"event": "api", "said": "refused"}], None, "problem", "refused"),
        ([_AWAKE, {"event": "api", "said": "unreachable"}], None, "problem", "unreachable"),
        ([_AWAKE, {"event": "api", "said": "a new word"}], None, "problem", "unknown"),
        ([{"event": "awake", "ours": False}], None, "problem", "unknown"),
        # A loop older than the knock: it woke, and cannot be tested.
        ([], (1000, ""), "problem", "unknown"),
        ([], (1011, "Concurrency limit reached"), "problem", None),
        ([], (1011, "Bot error"), "problem", None),
        ([{"event": "hello"}], None, "problem", None),
    ],
)
async def test_the_button_says_whether_a_call_would_be_taken(
    hosted: Cloud,
    gateway: Gateway,
    says: list[dict[str, Any]],
    closes: tuple[int, str] | None,
    verdict: str,
    our_api: str | None,
) -> None:
    gateway.says, gateway.closes = says, closes
    token, started = await _admin(), datetime.now(UTC)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://api") as client:
        answer = await client.post("/v1/ops/call-service/test", headers=_bearer(token))
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert (body["verdict"], body["our_api"]) == (verdict, our_api), body
    assert body["said"] and (body["awake_in_s"] is not None) == (our_api is not None)
    async with untenanted_session() as session:
        noted = await session.scalar(
            text(
                "SELECT count(*) FROM audit_log WHERE action = 'platform.call_service_tested' "
                "AND at >= :t"
            ),
            {"t": started},
        )
    assert noted == 1


async def test_the_button_does_not_hold_the_screen_for_a_slow_start(
    hosted: Cloud, gateway: Gateway
) -> None:
    gateway.starts_in_s = 1.0
    tried = await loop_wake.try_the_call_service(get_settings(), wait_s=0.2)
    assert tried.knock.state == "slow"
    assert call_service_routes._verdict(tried)[0] == "starting"
    await asyncio.wait(set(loop_wake._WAKINGS), timeout=5)


async def test_nothing_answers_at_the_address(
    hosted: Cloud, gateway: Gateway, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(loop_wake, "knock_address", lambda cfg: "ws://127.0.0.1:9/")
    tried = await loop_wake.try_the_call_service(get_settings())
    assert tried.knock.state == "unreachable"


# --- an owner about to test ---------------------------------------------------------------------


async def test_a_typed_number_starts_a_resting_service_once(
    hosted: Cloud, gateway: Gateway, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[str | None] = []

    async def note(job: str, *args: Any, job_id: str | None = None, **more: Any) -> str | None:
        assert job == "wake_call_loop"
        first = job_id not in asked
        asked.append(job_id)
        return job_id if first else None

    monkeypatch.setattr("apps.api.agents.trial_call_routes.enqueue", note)
    headers = await _owner(await _tenant())
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://api") as client:
        first = await client.post("/v1/trial/get-ready", headers=headers)
        second = await client.post("/v1/trial/get-ready", headers=headers)
    assert (first.status_code, first.json()) == (202, {"asked": True})
    assert second.json() == {"asked": len(set(asked)) == 2}

    hosted.answers[f"GET /v1/agents/{AGENT}"] = _agent(
        currentRevision={"phase": "Active", "readyReplicas": 0}
    )
    hosted.answers[f"GET /v1/agents/{AGENT}/sessions"] = _sessions(0)
    assert await wake_call_loop({}, {}) == "awake"
    assert await wake_call_loop({}, {}) == "ready"
    assert gateway.knocks == 1


async def test_on_our_own_server_nothing_is_started(gateway: Gateway) -> None:
    headers = await _owner(await _tenant())
    with configured(FakeCarrier(), engine="pipecat"):
        assert await wake_call_loop({}, {}) == "own_server"
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://api") as client:
            answer = await client.post("/v1/trial/get-ready", headers=headers)
    assert answer.json() == {"asked": False}
    assert gateway.knocks == 0


async def test_a_service_not_set_up_is_said_and_not_retried(gateway: Gateway) -> None:
    with configured(
        FakeCarrier(), engine="pipecat", **{**HOSTED, "voice_worker_service_host": None}
    ):
        assert await wake_call_loop({}, {}) in ("not_set_up", "hosted")
    assert gateway.knocks == 0
