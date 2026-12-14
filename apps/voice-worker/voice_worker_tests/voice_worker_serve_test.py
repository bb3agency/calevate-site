"""What the process says about itself between calls, and what it does when it hangs."""

from __future__ import annotations

import asyncio
import threading
import time

import httpx
import pytest
import serve
from serve import Board, Watchdog
from voice_worker.api_client import ApiClient

from voice_worker_tests.conftest import Stand, start_stand, worker_settings


async def _api_on_healthz(stand: Stand) -> str:
    async with httpx.AsyncClient() as http:
        for _ in range(50):
            facts = (await http.get(stand.address.replace("ws", "http") + "/healthz")).json()
            if facts["api"] != "unknown":
                break
            await asyncio.sleep(0.05)
    return str(facts["api"])


@pytest.mark.parametrize("token,says", [("t" * 32, "ok"), ("another-secret-" * 3, "refused")])
async def test_healthz_says_whether_our_api_takes_this_loop(token: str, says: str) -> None:
    stand, running = await start_stand(worker_api_token=token)
    try:
        assert await _api_on_healthz(stand) == says
    finally:
        for server, task in reversed(running):
            server.should_exit = True
            await task


@pytest.mark.parametrize(
    "answer,standing",
    [
        (httpx.Response(200), "ok"),
        (httpx.Response(401), "refused"),
        (httpx.Response(502), "unreachable"),
        # An API released before the question existed. Its calls work, so this is no fault.
        (httpx.Response(404), "unknown"),
        (httpx.ConnectError("no"), "unreachable"),
    ],
)
async def test_what_the_api_answered_is_read_for_what_it_means(
    answer: httpx.Response | Exception, standing: str
) -> None:
    def say(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == f"Bearer {'t' * 32}"
        if isinstance(answer, Exception):
            raise answer
        return answer

    client = httpx.AsyncClient(transport=httpx.MockTransport(say))
    api = ApiClient(worker_settings("http://api.test"), client=client)
    assert await api.standing() == standing
    await api.aclose()


async def test_a_fault_put_right_is_seen_before_the_next_minute(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    answers = [401, 200]

    def say(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(answers.pop(0) if len(answers) > 1 else answers[0])

    cfg = worker_settings("http://api.test")
    client = httpx.AsyncClient(transport=httpx.MockTransport(say))
    api = ApiClient(cfg, client=client)
    board = Board(cfg.max_calls)
    monkeypatch.setattr(serve, "_STANDING_AGAIN_S", 0.05)
    watching = asyncio.create_task(serve._watch_standing(board, api))
    try:
        for _ in range(500):
            if board.api == "ok":
                break
            await asyncio.sleep(0.01)
        assert board.api == "ok"
    finally:
        watching.cancel()
        await api.aclose()


async def test_one_question_our_api_missed_turns_nobody_away(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Callers are sent elsewhere while the loop says it cannot reach our API, and an API that is
    restarting is back before a call has given up on it."""
    answers = [200, 503, 200, 503, 503]
    seen: list[str] = []
    all_asked = asyncio.Event()

    def say(_request: httpx.Request) -> httpx.Response:
        seen.append(board.api)
        if not answers:
            all_asked.set()
            return httpx.Response(503)
        return httpx.Response(answers.pop(0))

    cfg = worker_settings("http://api.test")
    client = httpx.AsyncClient(transport=httpx.MockTransport(say))
    api = ApiClient(cfg, client=client)
    board = Board(cfg.max_calls)
    monkeypatch.setattr(serve, "_STANDING_AGAIN_S", 0.01)
    monkeypatch.setattr(serve, "_STANDING_EVERY_S", 0.01)
    watching = asyncio.create_task(serve._watch_standing(board, api))
    try:
        await asyncio.wait_for(all_asked.wait(), 10)
        assert seen == ["unknown", "ok", "ok", "ok", "ok", "unreachable"]
    finally:
        watching.cancel()
        await api.aclose()


async def test_a_process_whose_loop_hangs_is_ended_so_docker_starts_it_again() -> None:
    ended: list[int] = []
    gone = threading.Event()

    def give_up(code: int) -> None:
        ended.append(code)
        gone.set()

    watchdog = Watchdog(stuck_s=1.5, look_every_s=0.2, give_up=give_up)
    beating = asyncio.create_task(watchdog.beat())
    watchdog.start()
    await asyncio.sleep(3)
    assert not ended, "a loop that turns is left alone"
    time.sleep(2.5)  # noqa: ASYNC251  (the hang itself)
    assert gone.wait(1) and ended == [1]
    beating.cancel()
