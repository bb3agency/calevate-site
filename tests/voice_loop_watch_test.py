"""Our own call loop is asked whether it would take a call before a caller finds out (D-1098)."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from dataclasses import replace
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
from apps.api.core.errors import ProblemError
from apps.api.core.redis import get_redis
from apps.api.core.settings import get_settings
from apps.api.db.session import tenant_session, untenanted_session
from apps.api.engine import loop_health, outage, pipecat
from apps.api.engine.loop_health import LoopHealth, read_loop_health
from apps.api.engine.pipecat import PipecatEngine
from apps.api.main import app
from apps.api.ops import engine_setup_routes
from apps.api.reliability import loop_reading
from apps.workers import voice_loop_watch
from sqlalchemy import text
from tests.own_loop_fakes import LOOP_SETTINGS, FakeCarrier, configured, loop_says
from whyb_shared.voice_session import SESSIONS_PATH

_RUNNING: dict[str, Any] = {
    "status": "ok",
    "calls": 3,
    "max_calls": 20,
    "full": False,
    "refused": 0,
    "reports_pending": 0,
    "api": "ok",
}


@pytest.fixture
def asked(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[Any]]:
    """What the loop answers, one answer per asking and the last of them from then on."""
    answers: list[Any] = [httpx.Response(200, json=_RUNNING)]

    def say(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "https://loop.example.test/healthz"
        secret = LOOP_SETTINGS["voice_worker_api_token"]
        assert request.headers["authorization"] == f"Bearer {secret}"
        answer = answers.pop(0) if len(answers) > 1 else answers[0]
        if isinstance(answer, Exception):
            raise answer
        return httpx.Response(answer.status_code, content=answer.content)

    real = httpx.AsyncClient
    monkeypatch.setattr(
        "apps.api.engine.loop_health.httpx.AsyncClient",
        lambda **kwargs: real(transport=httpx.MockTransport(say), **kwargs),
    )
    monkeypatch.setattr(voice_loop_watch, "SECOND_LOOK_S", 0)
    with configured(FakeCarrier(), engine="pipecat"):
        yield answers


@pytest.fixture
def raised(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    codes: list[str] = []
    monkeypatch.setattr(voice_loop_watch, "alert", lambda _stage, code, **_: codes.append(code))
    return codes


def _facts(**over: Any) -> httpx.Response:
    return httpx.Response(200, json={**_RUNNING, **over})


@pytest.mark.parametrize(
    "answer,code,ok",
    [
        (httpx.ConnectError("no"), "voice_loop_down", False),
        (httpx.Response(503, json=_RUNNING), "voice_loop_down", False),
        (httpx.Response(200, text="<html>a proxy's page</html>"), "voice_loop_down", False),
        (_facts(api="refused"), "voice_loop_secret_refused", False),
        (_facts(calls=20, full=True), "voice_loop_full", True),
        (_facts(), None, True),
        # A release older than the question says nothing about it.
        (
            httpx.Response(200, json={"status": "ok", "calls": 0, "max_calls": 20, "full": False}),
            None,
            True,
        ),
        # Our API may be up and the loop's way to it broken: every caller is turned away.
        (_facts(api="unreachable"), "voice_loop_down", False),
    ],
)
async def test_one_reading_decides_the_alarm_and_the_consoles_answer(
    asked: list[Any], raised: list[str], answer: Any, code: str | None, ok: bool
) -> None:
    asked[:] = [answer]
    await voice_loop_watch.watch_voice_loop({})
    assert raised == ([code] if code else [])
    said = await engine_setup_routes._loop_health(get_settings())
    assert (said.label, said.ok) == ("Our call loop", ok)


async def test_a_loop_that_is_back_on_the_second_look_raises_nothing(
    asked: list[Any], raised: list[str]
) -> None:
    asked[:] = [httpx.ConnectError("restarting"), _facts()]
    assert await voice_loop_watch.watch_voice_loop({}) == "passing"
    assert raised == []


@pytest.mark.parametrize(
    "answer,standing",
    [
        (_facts(), "takes_calls"),
        (_facts(calls=20, full=True), "full"),
        (httpx.ConnectError("no"), "down"),
        (httpx.Response(503, json=_RUNNING), "down"),
        (_facts(api="refused"), "down"),
        # It is up, and whoever picked up would hear eight seconds of nothing and a closed line.
        (_facts(api="unreachable"), "down"),
    ],
)
async def test_one_reading_serves_every_dial_for_a_few_seconds(
    asked: list[Any], answer: Any, standing: str
) -> None:
    await get_redis().delete(loop_reading.KEY)
    asked[:] = [answer, AssertionError("asked twice")]
    try:
        first = await loop_health.loop_reading(get_settings())
        assert first.standing == standing
        assert await loop_health.loop_reading(get_settings()) == first
        # Older than a dial goes by: the loop is asked again.
        old = replace(first, taken_at=first.taken_at - loop_reading.DIAL_READING_S - 1)
        await loop_reading.keep_reading(old)
        asked[:] = [_facts(calls=4)]
        again = await loop_health.loop_reading(get_settings())
        assert (again.standing, again.calls, again.max_calls) == ("takes_calls", 4, 20)
    finally:
        await get_redis().delete(loop_reading.KEY)


async def test_the_reading_for_ringing_phones_is_kept_and_one_lost_request_is_not_an_outage(
    asked: list[Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(voice_loop_watch, "AGAIN_S", 0)
    try:
        asked[:] = [httpx.ConnectError("lost"), _facts()]
        assert await voice_loop_watch.read_voice_loop({}) == "takes_calls"
        asked[:] = [httpx.ConnectError("gone")]
        assert await voice_loop_watch.read_voice_loop({}) == "down"
        kept = await loop_reading.kept_reading()
        assert kept is not None and kept.standing == "down"
        assert kept.younger_than(loop_reading.ANSWER_READING_S)
        # Holding another secret it says no counts, and what is wrong.
        asked[:] = [httpx.Response(200, json={"status": "ok", "api": "refused"})]
        assert await voice_loop_watch.read_voice_loop({}) == "down"
    finally:
        await get_redis().delete(loop_reading.KEY)


async def test_the_hold_on_dials_is_not_lifted_while_the_loop_is_down(
    asked: list[Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(pipecat, "loop_reading", loop_says("down"))
    with pytest.raises(ProblemError):
        await PipecatEngine().find_placed_call(outage.PROBE_REFERENCE)
    # Whether a person was rung is the phone company's to say, loop or no loop.
    assert await PipecatEngine().find_placed_call(str(uuid4())) is None
    monkeypatch.setattr(pipecat, "loop_reading", loop_says("full"))
    assert await PipecatEngine().find_placed_call(outage.PROBE_REFERENCE) is None


async def _on_the_loop() -> list[tuple[UUID, str]]:
    async with untenanted_session() as session:
        rows = await session.execute(
            text(
                "SELECT tenant_id, engine_agent_ref FROM engine_agent_routes "
                "WHERE engine = 'pipecat' AND left_at IS NULL AND active"
            )
        )
        return [(UUID(str(row[0])), str(row[1])) for row in rows.all()]


async def _set_active(routes: list[tuple[UUID, str]], *, active: bool) -> None:
    for tenant_id, ref in routes:
        async with tenant_session(tenant_id) as session:
            await session.execute(
                text("UPDATE engine_agent_routes SET active = :a WHERE engine_agent_ref = :r"),
                {"a": active, "r": ref},
            )


async def test_the_loop_is_asked_while_one_agent_is_on_it_and_not_before(
    asked: list[Any], raised: list[str]
) -> None:
    """Before the switch one agent is tried on it, and that agent's callers count too."""
    asked[:] = [httpx.ConnectError("down")]
    tenant_id, ref = uuid4(), f"pipecat:{uuid4()}"
    # The table is every test's: an agent another test left there would answer for ours.
    others = await _on_the_loop()
    await _set_active(others, active=False)
    try:
        with configured(FakeCarrier(), engine="bolna"):
            assert await voice_loop_watch.watch_voice_loop({}) == "not_in_use"
            async with tenant_session(tenant_id) as session:
                await session.execute(
                    text(
                        "INSERT INTO engine_agent_routes (engine, engine_agent_ref, tenant_id, "
                        "agent_id, active, created_at, updated_at) "
                        "VALUES ('pipecat', :r, :t, :a, true, now(), now())"
                    ),
                    {"r": ref, "t": tenant_id, "a": uuid4()},
                )
            assert await voice_loop_watch.watch_voice_loop({}) == "down"
        assert raised == ["voice_loop_down"]
    finally:
        await _set_active([(tenant_id, ref)], active=False)
        await _set_active(others, active=True)


async def test_pipecat_cloud_unread_and_a_missing_address_raise_nothing(
    asked: list[Any], raised: list[str]
) -> None:
    asked[:] = [AssertionError("nothing is there to ask")]
    for over, state in (
        # No private key saved: Pipecat Cloud cannot be read, and its loop is not stopped for it.
        (
            {
                "voice_worker_runs_on": "pipecat_cloud",
                "voice_worker_service_host": "whyb-voice.whyb",
                "pipecat_cloud_private_key": None,
            },
            "hosted",
        ),
        ({"voice_worker_stream_url": None}, "unset"),
    ):
        with configured(FakeCarrier(), engine="pipecat", **over):
            assert await read_loop_health(get_settings()) == LoopHealth(state)  # type: ignore[arg-type]
            await voice_loop_watch.watch_voice_loop({})
    assert raised == []


@pytest.mark.parametrize(
    "token,status", [(LOOP_SETTINGS["voice_worker_api_token"], 200), ("", 401)]
)
async def test_the_api_tells_the_loop_whether_its_secret_is_ours(token: str, status: int) -> None:
    with configured(FakeCarrier()):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://api"
        ) as client:
            answer = await client.get(SESSIONS_PATH, headers={"Authorization": f"Bearer {token}"})
    assert answer.status_code == status


async def test_a_dial_that_looked_while_another_was_answered_does_not_ask_again(
    asked: list[Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    asked[:] = [_facts(), httpx.Response(429)]
    await get_redis().delete(loop_reading.KEY)
    cfg, real = get_settings(), loop_health.kept_reading
    slow = True

    async def late() -> loop_reading.LoopReading | None:
        nonlocal slow
        found = await real()
        if slow:
            slow = False
            # The other dial asks and is answered before this one has read its own look.
            assert (await loop_health.loop_reading(cfg)).standing == "takes_calls"
        return found

    monkeypatch.setattr(loop_health, "kept_reading", late)
    assert (await loop_health.loop_reading(cfg)).standing == "takes_calls"
    assert len(asked) == 1


async def test_dials_that_go_out_together_ask_the_loop_once(asked: list[Any]) -> None:
    """The loop's address takes one question a second with a few to spare. Refused by it, a dial
    reads the loop as down: ringing callers get a busy line and every dial is held."""
    asked[:] = [_facts(), *(httpx.Response(429) for _ in range(9))]
    await get_redis().delete(loop_reading.KEY)
    cfg = get_settings()
    readings = await asyncio.gather(*(loop_health.loop_reading(cfg) for _ in range(8)))
    assert {reading.standing for reading in readings} == {"takes_calls"}
    assert len(asked) == 9
    assert (await loop_health.loop_reading(cfg)).standing == "takes_calls" and len(asked) == 9
