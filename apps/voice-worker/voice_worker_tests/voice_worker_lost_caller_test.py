"""A stream that ends says nothing of why, so the loop says when it was the one to end it, and keeps
our API told of what was said for the process that may have to go on (D-1122)."""

from __future__ import annotations

import asyncio
import json
import time

import httpx
import pytest
from voice_worker import api_client
from voice_worker import call as call_module

from voice_worker_tests.conftest import (
    OPENING,
    Stand,
    report_of,
    said_by,
    start_stand,
    worker_settings,
)
from voice_worker_tests.doubles import Reply

LONG = "We open at nine in the morning and close at six in the evening on every day of the week. "


async def test_a_call_the_agent_ends_is_said_to_end_before_its_stream_does(stand: Stand) -> None:
    key, call = stand.call(Reply(["Goodbye."], calls=[("end_call", {})]), words=("that is all",))
    phone = await stand.phone(key)
    await phone.until_agent_stops()
    phone.say(0.6)
    await asyncio.wait_for(phone.closed.wait(), 15)
    closed = time.monotonic()
    report = await report_of(call)
    assert len(call.left) == 1 and call.left[0] <= closed
    assert (report["end_reason"], report["cut_off"]) == ("agent_finished", False)
    assert call.opened[0]["announces"] is True


async def test_a_call_closed_because_nobody_says_anything_is_said_to_end_too(stand: Stand) -> None:
    """Unsaid, it is taken for a broken line: the caller is connected again and the silence is
    paid for twice."""
    key, call = stand.call(loop={"idle_seconds": 2})
    phone = await stand.phone(key)
    await phone.until_agent_stops()
    await asyncio.wait_for(phone.closed.wait(), 15)
    report = await report_of(call)
    assert len(call.left) == 1
    assert (report["end_reason"], report["cut_off"]) == ("silence", False)


async def test_a_stream_that_ends_by_itself_is_not(stand: Stand) -> None:
    key, call = stand.call()
    phone = await stand.phone(key)
    await phone.until_agent_stops()
    await phone.hang_up()
    report = await report_of(call)
    assert not call.left and report["cut_off"] is True


async def test_what_was_heard_is_kept_while_the_call_goes_on(
    stand: Stand, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(call_module, "_SO_FAR_EVERY_S", 0.3)
    monkeypatch.setattr(call_module, "_SO_FAR_SHARE_PER_MIN", 6000)
    key, call = stand.call(Reply([LONG]), words=("your hours",))
    phone = await stand.phone(key)
    await phone.until_agent_stops()
    phone.say(0.6)
    await phone.until_agent_speaks()
    await asyncio.sleep(1.5)
    told = call.so_far[-1]
    assert told["engine_call_id"] == call.session["engine_call_id"]
    assert [turn["text"] for turn in told["turns"]][:2] == [OPENING, "your hours"]
    heard = told["turns"][2]["text"]
    assert heard and LONG.startswith(heard) and heard != LONG.strip(), "not what was never heard"
    await phone.hang_up()
    await report_of(call)


async def test_an_opening_the_line_broke_before_is_said(stand: Stand) -> None:
    key, call = stand.call(
        part=1, came_back={"note": "The line broke.", "began_ms": 2000, "turns": []}
    )
    phone = await stand.phone(key)
    await phone.until_agent_stops()
    await phone.hang_up()
    assert said_by(await report_of(call), "agent") == [OPENING] and not call.asked


async def test_a_process_that_must_stop_leaves_its_callers_to_the_next() -> None:
    stand, running = await start_stand(drain_seconds=1)
    (behind, behind_task), (server, server_task) = running
    moving, one = stand.call(comes_back=True)
    staying, two = stand.call()
    first, second = await stand.phone(moving), await stand.phone(staying)
    await asyncio.gather(first.until_agent_stops(), second.until_agent_stops())
    server.handle_exit(15, None)
    await asyncio.wait_for(server_task, 40)
    left, ended = await report_of(one), await report_of(two)
    assert said_by(left, "agent") == [OPENING], "no goodbye to somebody who is not going"
    assert not one.left and left["cut_off"] is True
    assert one.so_far[-1]["end_reason"] == left["end_reason"] == "shut_down"
    assert [turn["text"] for turn in one.so_far[-1]["turns"]] == [OPENING]
    assert (
        two.left and ended["cut_off"] is False and len(said_by(ended, "agent")[-1]) > len(OPENING)
    )
    behind.should_exit = True
    await behind_task


async def test_calls_that_ring_together_do_not_all_take_the_last_place() -> None:
    stand, running = await start_stand(max_calls=2)
    try:
        calls = [stand.call() for _ in range(5)]
        for _, call in calls:
            call.open_wait_s = 1.0
        phones = await asyncio.gather(
            *(stand.phone(key) for key, _ in calls), return_exceptions=True
        )
        await asyncio.sleep(0.6)
        assert sum(len(call.opened) for _, call in calls) == 2
        assert stand.board.calls == 2 and stand.board.refused == 3
        for phone in stand.phones:
            if phone in phones:
                await phone.hang_up()
        for _ in range(100):
            if not stand.board.calls:
                break
            await asyncio.sleep(0.05)
        assert stand.board.calls == 0
        key, _ = stand.call()
        await (await stand.phone(key)).until_agent_speaks()
    finally:
        for phone in stand.phones:
            await phone.hang_up()
        for server, task in reversed(running):
            server.should_exit = True
            await task


@pytest.mark.parametrize(("answers", "asked"), [([503, 200], 2), ([404], 1), ([503, 503], 2)])
async def test_leaving_is_said_twice_and_holds_nobody_up(answers: list[int], asked: int) -> None:
    seen: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(f"{request.url.path}?{request.url.query.decode()}")
        return httpx.Response(answers[len(seen) - 1])

    client = httpx.AsyncClient(transport=httpx.MockTransport(answer))
    api = api_client.ApiClient(worker_settings("http://api"), client=client)
    await api.leaving("pipecat:t:c", 1)
    assert seen == ["/v1/worker/voice/pipecat:t:c/leaving?part=1"] * asked


async def test_each_turn_is_kept_when_it_ends_and_not_ten_seconds_later(
    stand: Stand, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A process that dies takes along only what was said since the last keeping."""
    monkeypatch.setattr(call_module, "_SO_FAR_SHARE_PER_MIN", 6000, raising=False)
    key, call = stand.call("We open at nine.", words=("your hours",))
    phone = await stand.phone(key)
    await phone.until_agent_stops()
    phone.say(0.6)
    await phone.until_agent_speaks()
    await phone.until_agent_stops()
    await asyncio.sleep(1.5)
    assert [turn["text"] for turn in call.so_far[-1]["turns"]] == [
        OPENING,
        "your hours",
        "We open at nine.",
    ]
    await phone.hang_up()
    await report_of(call)


def test_the_keepings_of_a_full_process_stay_inside_their_share_of_the_apis_limit() -> None:
    for places in (1, 5, 20, 50, 200):
        gap = call_module.so_far_gap_s(places)
        assert gap >= 1.0
        assert places * 60 / gap <= 300


async def test_what_a_tool_found_is_kept_and_given_to_the_model_that_goes_on(
    stand: Stand, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(call_module, "_SO_FAR_SHARE_PER_MIN", 6000)
    key, call = stand.call(
        Reply(["Let me book it. "], calls=[("book_visit", {"day": "Friday"})]),
        "It is booked for Friday.",
        words=("book friday",),
    )
    call.session["tools"] = [
        {
            "name": "book_visit",
            "description": "Book a visit.",
            "properties": {"day": {"type": "string", "description": "The day"}},
            "required": ["day"],
            "url": f"{stand.doubles}/tools/{key}/book_visit",
            "headers": {},
        }
    ]
    call.tool_answers["book_visit"] = {"status": "booked", "slot": "Friday 10:00"}
    phone = await stand.phone(key)
    await phone.until_agent_stops()
    phone.say(0.6)
    await phone.until_agent_stops(quiet_s=1.2)
    await asyncio.sleep(1.5)
    (kept,) = call.so_far[-1]["tool_runs"]
    assert kept["name"] == "book_visit" and "Friday 10:00" in kept["answer"]
    await phone.hang_up()
    assert (await report_of(call))["tool_runs"][0]["name"] == "book_visit"

    # The process died; another goes on from what was kept.
    back = {
        "note": "The line broke.",
        "began_ms": 9000,
        "turns": [
            {"speaker": "agent", "text": OPENING, "start_ms": 0, "end_ms": 2000},
            {"speaker": "caller", "text": "book friday", "start_ms": 3000, "end_ms": 4000},
            {"speaker": "agent", "text": "Let me book it.", "start_ms": 4500, "end_ms": 5500},
        ],
        "tool_runs": [{**kept, "at_ms": 5000}],
    }
    again, goes_on = stand.call(
        "Sorry, the line broke. You are booked for Friday.", part=1, came_back=back, first_words=""
    )
    phone = await stand.phone(again)
    await phone.until_agent_stops()
    await phone.hang_up()
    asked = json.dumps(goes_on.asked[0]["contents"])
    for said in ("book friday", "Let me book it.", "Friday 10:00"):
        assert said in asked
    assert asked.index("Let me book it.") < asked.index("Friday 10:00")
    assert said_by(await report_of(goes_on), "agent") == [
        "Sorry, the line broke. You are booked for Friday."
    ]
