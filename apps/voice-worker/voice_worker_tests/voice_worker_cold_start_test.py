"""A copy that starts while somebody waits: what they said meanwhile, and the knock that starts one
before they ring."""

from __future__ import annotations

import asyncio
import json
import time
from types import SimpleNamespace
from typing import Any

import bot
import httpx
import pytest
from fastapi import FastAPI, WebSocket
from starlette.testclient import TestClient
from voice_worker.api_client import ApiClient
from voice_worker.carrier import LateAudio
from voice_worker.knock import answer_a_knock
from whyb_shared.loop_knock import is_knock, is_ours, knock_body

from voice_worker_tests.conftest import OPENING, Stand, report_of, said_by, worker_settings
from voice_worker_tests.doubles import Reply

TOKEN = "t" * 32


async def test_what_was_said_to_nobody_is_not_heard_late(stand: Stand) -> None:
    """Twenty seconds of "hello?" into a line that was still being connected: the opening is said
    whole, nothing answers the old words, and the live ones are heard as ever."""
    key, call = stand.call(Reply(["We are open from nine to six."]), words=("when are you open",))
    phone = await stand.phone(key, waited_s=20.0)
    await phone.until_agent_stops()
    phone.say(1.0)
    await phone.until_agent_stops()
    await phone.hang_up()
    report = await report_of(call)

    assert said_by(report, "agent") == [OPENING, "We are open from nine to six."]
    assert said_by(report, "caller") == ["when are you open"]
    assert report["interruptions"] == 0
    assert report["stale_audio_ms"] == pytest.approx(19_000, abs=1_000)
    # Nor is it paid for.
    assert report["spend"]["heard_seconds"] < 15


async def test_the_hello_of_an_ordinary_call_is_kept(stand: Stand) -> None:
    """Somebody we ring says hello while their call is still being opened. Their opening waits for
    it, so it is heard, however the pieces come."""
    key, call = stand.call(
        words=("hello",),
        direction="outbound",
        manners={"wait_to_open_ms": 10_000},
    )
    phone = await stand.phone(key, waited_s=3.0)
    began = time.monotonic()
    await phone.until_agent_stops()
    assert time.monotonic() - began < 10
    await phone.hang_up()
    report = await report_of(call)
    assert said_by(report, "agent") == [OPENING]
    assert report["stale_audio_ms"] == 0


class _Clock:
    def __init__(self) -> None:
        self.at = 1_766_000_000.0

    def __call__(self) -> float:
        return self.at


def _stamp(clock: _Clock, age_s: float) -> str:
    return str(round((clock.at - age_s) * 1000))


def test_only_old_sound_is_left_out_and_never_after_the_first_that_is_not() -> None:
    clock = _Clock()
    late = LateAudio(now=clock)
    assert late.is_old(_stamp(clock, 12), 0.02)
    assert late.is_old(_stamp(clock, 1.5), 0.02)
    assert not late.is_old(_stamp(clock, 0.4), 0.02)
    assert late.over and late.left_out_ms == 40
    # The network stalled in the middle of the call: the caller said this to the agent.
    assert not late.is_old(_stamp(clock, 12), 0.02)


@pytest.mark.parametrize("age_s", [6.0, 120.0])
def test_a_wrong_clock_does_not_make_the_agent_deaf(age_s: float) -> None:
    clock = _Clock()
    late = LateAudio(now=clock)
    heard = 0
    for _ in range(100):
        heard += not late.is_old(_stamp(clock, age_s), 0.02)
        clock.at += 0.02
    assert heard > 70
    assert late.left_out_ms <= 600


@pytest.mark.parametrize("stamp", ["0", "", None, "soon", "-5"])
def test_a_stamp_that_is_no_time_leaves_nothing_out(stamp: object) -> None:
    late = LateAudio()
    assert not late.is_old(stamp, 0.02)
    assert late.over


def test_a_clock_behind_the_phone_companys_leaves_nothing_out() -> None:
    clock = _Clock()
    assert not LateAudio(now=clock).is_old(_stamp(clock, -30), 0.02)


def _door(answers: int) -> tuple[TestClient, list[httpx.Request]]:
    asked: list[httpx.Request] = []

    def say(request: httpx.Request) -> httpx.Response:
        asked.append(request)
        return httpx.Response(answers)

    cfg = worker_settings("http://api.test")
    app = FastAPI()

    @app.websocket("/ws")
    async def door(websocket: WebSocket) -> None:
        await websocket.accept()
        body = json.loads(websocket.query_params["body"])
        client = httpx.AsyncClient(transport=httpx.MockTransport(say))
        await answer_a_knock(websocket, body, cfg, ApiClient(cfg, client=client))

    return TestClient(app), asked


@pytest.mark.parametrize("status,said", [(200, "ok"), (401, "refused"), (503, "unreachable")])
def test_a_knock_of_ours_hears_what_our_api_says(status: int, said: str) -> None:
    client, _ = _door(status)
    with client.websocket_connect("/ws", params={"body": json.dumps(knock_body(TOKEN))}) as ws:
        assert ws.receive_json() == {"event": "awake", "ours": True}
        assert ws.receive_json() == {"event": "api", "said": said}


def test_a_strangers_knock_is_let_go_at_once_and_asks_nothing() -> None:
    client, asked = _door(200)
    with client.websocket_connect("/ws", params={"body": json.dumps(knock_body("x" * 32))}) as ws:
        assert ws.receive_json() == {"event": "awake", "ours": False}
        assert ws.receive()["type"] == "websocket.close"
    assert asked == []


def test_a_proof_is_good_for_minutes_and_for_one_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    body = knock_body(TOKEN)
    assert is_knock(body) and is_ours(body, TOKEN) and not is_ours(body, "y" * 32)
    now = time.time()
    monkeypatch.setattr("whyb_shared.loop_knock.time.time", lambda: now + 600)
    assert not is_ours(body, TOKEN)
    for odd in ({"warm": True}, {"warm": {"at": "1", "proof": 2}}, {"c": "x"}, "text", None):
        assert not is_ours(odd, TOKEN)
    assert not is_knock({"c": "x"}) and not is_knock(None)


async def test_the_platforms_program_is_given_a_knock_like_a_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`bot` is what Pipecat Cloud runs. A knock must not be taken for a call that never began."""
    knocked: list[Any] = []

    async def answered(websocket: Any, body: Any, cfg: Any, api: Any) -> None:
        knocked.append(body)

    async def never(*args: Any, **more: Any) -> None:
        raise AssertionError("no call came")

    monkeypatch.setattr(bot, "settings", lambda: worker_settings("http://api.test"))
    monkeypatch.setattr(bot, "set_up_logging", lambda level: None)
    monkeypatch.setattr(bot, "answer_a_knock", answered)
    monkeypatch.setattr(bot, "talk", never)
    body = knock_body(TOKEN)
    await asyncio.wait_for(bot.bot(SimpleNamespace(body=body, websocket=None)), 5)  # type: ignore[arg-type]
    assert knocked == [body]
