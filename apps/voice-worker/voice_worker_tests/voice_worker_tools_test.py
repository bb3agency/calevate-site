"""The agent doing things mid-call."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

from voice_worker_tests.conftest import OPENING, Stand, report_of, said_by
from voice_worker_tests.doubles import NOBODY_FREE, Reply


def booking(stand: Stand, key: str, **over: Any) -> list[dict[str, Any]]:
    return [
        {
            "name": "book_visit",
            "description": "Book a visit.",
            "properties": {"day": {"type": "string", "description": "The day"}},
            "required": ["day"],
            "url": f"{stand.doubles}/tools/{key}/book_visit",
            "headers": {"X-Agent-Secret": "s3cret"},
            **over,
        }
    ]


def with_tools(stand: Stand, *replies: Reply | str, words: tuple[str, ...], **over: Any):  # type: ignore[no-untyped-def]
    key, call = stand.call(*replies, words=words)
    call.session["tools"] = booking(stand, key, **over)
    return key, call


async def test_a_tool_runs_and_the_answer_is_spoken(stand: Stand) -> None:
    key, call = with_tools(
        stand,
        Reply(["Let me check. "], calls=[("book_visit", {"day": "Friday"})]),
        "It is booked for Friday.",
        "Goodbye.",
        words=("come on friday", "thanks"),
    )
    call.tool_answers["book_visit"] = {"status": "booked", "say": "Booked for Friday."}
    phone = await stand.phone(key)
    await phone.until_agent_stops()
    phone.say(0.6)
    await phone.until_agent_stops(quiet_s=1.2)
    phone.say(0.6)
    await phone.until_agent_stops()
    await phone.hang_up()
    report = await report_of(call)

    name, values, headers = call.tools[0]
    assert (name, values, headers["x-agent-secret"]) == (
        "book_visit",
        {"day": "Friday"},
        "s3cret",
    )
    offered = call.asked[0]["tools"][0]
    declared = offered.get("functionDeclarations") or offered.get("function_declarations")
    assert {d["name"] for d in declared} == {"book_visit", "end_call"}
    assert "Booked for Friday." in json.dumps(call.asked[1]["contents"])
    assert said_by(report, "agent") == [
        OPENING,
        "Let me check. It is booked for Friday.",
        "Goodbye.",
    ]
    # What was said before the tool stands before it, and what came of it after.
    shape = [
        next(iter(part)) if "text" not in part else part["text"]
        for content in call.asked[2]["contents"]
        for part in content["parts"]
    ]
    assert shape[2] == "Let me check."
    assert shape[3] in ("functionCall", "function_call")
    assert shape[4] in ("functionResponse", "function_response")
    assert shape[5:] == ["It is booked for Friday.", "thanks"]


async def test_a_slow_tool_is_covered_by_its_own_line(stand: Stand) -> None:
    key, call = with_tools(
        stand,
        Reply(calls=[("book_visit", {"day": "Friday"})]),
        "All done.",
        words=("come on friday",),
        say_before="One minute, booking it.",
    )
    call.tool_wait_s = 2.0
    phone = await stand.phone(key)
    await phone.until_agent_stops()
    phone.say(0.6)
    await phone.until_agent_stops(quiet_s=1.5)
    await phone.hang_up()
    assert said_by(await report_of(call), "agent")[1:] == ["One minute, booking it. All done."]


@pytest.mark.parametrize("answer", [500, 422])
async def test_a_tool_that_fails_is_never_told_as_done(stand: Stand, answer: int) -> None:
    key, call = with_tools(
        stand,
        Reply(calls=[("book_visit", {"day": "Friday"})]),
        "I could not book it.",
        words=("come on friday",),
    )
    call.tool_answers["book_visit"] = answer
    phone = await stand.phone(key)
    await phone.until_agent_stops()
    phone.say(0.6)
    await phone.until_agent_stops()
    await phone.hang_up()
    await report_of(call)
    assert '"failed"' in json.dumps(call.asked[1]["contents"]).replace('\\"', '"')


async def test_a_booking_made_while_the_caller_spoke_is_not_lost(stand: Stand) -> None:
    key, call = with_tools(
        stand,
        Reply(calls=[("book_visit", {"day": "Friday"})]),
        "In the morning, then.",
        "Yes, it is booked.",
        words=("come on friday", "in the morning please", "is it booked"),
    )
    call.tool_wait_s = 2.5
    call.tool_answers["book_visit"] = {"status": "booked", "say": "Booked for Friday."}
    phone = await stand.phone(key)
    await phone.until_agent_stops()
    phone.say(0.6)
    await asyncio.sleep(1.5)
    phone.say(0.6)
    await phone.until_agent_stops()
    await asyncio.sleep(1.5)
    phone.say(0.6)
    await phone.until_agent_stops()
    await phone.hang_up()
    await report_of(call)
    assert len(call.tools) == 1
    assert "Booked for Friday." in json.dumps(call.asked[2]["contents"])


async def test_puts_the_caller_through(stand: Stand) -> None:
    key, call = stand.call(
        Reply(calls=[("transfer_call_to_team", {})]), words=("a person please", "okay thank you")
    )
    call.session["hand_over"] = {
        "trigger": "When they ask for a person.",
        "say_before": "I am putting you through to my colleague now.",
    }
    phone = await stand.phone(key)
    await phone.until_agent_stops()
    phone.say(0.6)
    await phone.until_agent_speaks()
    # Thanks spoken over the last words neither stops them nor the hand-over.
    phone.say(0.8)
    await phone.until_agent_stops(quiet_s=0.8)
    assert call.handed_over == 1
    # The carrier takes the call off the stream.
    await phone.hang_up()
    report = await report_of(call)
    assert report["end_reason"] == "handed_over"
    assert said_by(report, "agent")[-1] == "I am putting you through to my colleague now."
    assert len(call.asked) == 1


async def test_a_hand_over_that_fails_is_owned_up_to(stand: Stand) -> None:
    key, call = stand.call(
        Reply(calls=[("transfer_call_to_team", {})]),
        "Nobody is free, can we call you back?",
        words=("a person please",),
    )
    call.session["hand_over"] = {"trigger": "When they ask.", "say_before": "Connecting you."}
    call.hand_over_status = 409
    phone = await stand.phone(key)
    await phone.until_agent_stops()
    phone.say(0.6)
    await phone.until_agent_stops(quiet_s=1.5)
    await phone.hang_up()
    report = await report_of(call)
    assert said_by(report, "agent")[-1].endswith("Nobody is free, can we call you back?")
    assert NOBODY_FREE in json.dumps(call.asked[1]["contents"]), "in our API's own words"
    assert report["end_reason"] == "caller_hung_up"


@pytest.mark.parametrize(("status", "reason"), [(200, "handed_over"), (409, "caller_hung_up")])
async def test_a_stream_that_closes_before_the_answer_waits_for_it(
    stand: Stand, status: int, reason: str
) -> None:
    key, call = stand.call(Reply(calls=[("transfer_call_to_team", {})]), words=("a person",))
    call.session["hand_over"] = {"trigger": "When they ask.", "say_before": "Connecting you."}
    call.hand_over_status, call.hand_over_wait_s = status, 1.5
    phone = await stand.phone(key)
    await phone.until_agent_stops()
    phone.say(0.6)
    await phone.until_agent_stops(quiet_s=0.2)
    async with asyncio.timeout(5):
        while not call.handed_over:  # noqa: ASYNC110 - the double counts, it does not signal
            await asyncio.sleep(0.02)
    await phone.hang_up()
    report = await report_of(call)
    assert report["end_reason"] == reason
    assert report["recorded"] is True and call.recording, "the audio was there before the report"
