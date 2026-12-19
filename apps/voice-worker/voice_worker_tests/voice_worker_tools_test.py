"""The agent doing things mid-call."""

from __future__ import annotations

import asyncio
import io
import json
import wave
from datetime import datetime
from typing import Any

import pytest
from voice_worker.lines import line_for
from whyb_shared.voice_session import VoiceSession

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
    call.tool_answers["book_visit"] = {
        "status": "booked",
        "say": "Read 'slot' out.",
        "slot": "Friday, ten",
    }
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
    assert "Friday, ten" in json.dumps(call.asked[2]["contents"]), (
        "what it found, and not only the advice"
    )


async def test_okay_while_it_looks_does_not_call_the_tool_off(stand: Stand) -> None:
    """ "Let me check." "Okay." Taken for a turn, the okay threw the tool's answer away."""
    key, call = with_tools(
        stand,
        Reply(["Let me check. "], calls=[("book_visit", {"day": "Friday"})]),
        "It is booked for Friday.",
        words=("come on friday", "okay"),
    )
    call.session["turn_taking"] = {"listening": ["okay"]}
    call.tool_wait_s = 3.0
    call.tool_answers["book_visit"] = {"status": "booked", "say": "Booked for Friday."}
    phone = await stand.phone(key)
    await phone.until_agent_stops()
    phone.say(0.6)
    await phone.until_agent_stops(quiet_s=0.3)
    phone.say(0.4)
    await phone.until_agent_stops(quiet_s=1.0)
    await phone.hang_up()
    report = await report_of(call)
    assert said_by(report, "caller") == ["come on friday", "okay"]
    assert said_by(report, "agent")[-1].endswith("It is booked for Friday.")
    assert len(call.asked) == 2 and len(call.tools) == 1
    assert "Booked for Friday." in json.dumps(call.asked[1]["contents"])


async def test_puts_the_caller_through(stand: Stand) -> None:
    key, call = stand.call(
        Reply(calls=[("transfer_call_to_team", {"reason": "Wants to move an order to Friday."})]),
        words=("a person please", "okay thank you"),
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
    # What the person on a warm hand-over hears the caller wants.
    assert call.hand_over_asks == [{"reason": "Wants to move an order to Friday."}]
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


async def test_a_carrier_that_moves_the_caller_when_we_leave_is_left(stand: Stand) -> None:
    key, call = stand.call(Reply(calls=[("transfer_call_to_team", {})]), words=("get me a person",))
    call.session["hand_over"] = {"trigger": "When they ask.", "say_before": "Connecting you."}
    call.hand_over_closes = True
    phone = await stand.phone(key, carrier="exotel")
    await phone.until_agent_stops()
    phone.say(0.8)
    await asyncio.wait_for(phone.closed.wait(), 10)
    report = await report_of(call)
    assert report["end_reason"] == "handed_over"
    assert said_by(report, "agent")[-1] == "Connecting you."


async def test_a_caller_who_comes_back_is_spoken_to_where_the_call_was(stand: Stand) -> None:
    """No second opening and no second notice: the model is told what was said and that nobody
    picked up. The recording is the whole call, with the time away as silence."""
    note = "Nobody picked up. Say so and offer a call-back."
    key, call = stand.call("Nobody is free just now. Shall we call you?", "Okay, at five.")
    call.words.append("call me at five")
    before = io.BytesIO()
    with wave.open(before, "wb") as audio:
        audio.setnchannels(2)
        audio.setsampwidth(2)
        audio.setframerate(8000)
        audio.writeframes(b"" * 2 * 8000)
    call.recording = before.getvalue()
    call.session |= {
        "first_words": "",
        "part": 1,
        "came_back": {
            "turns": [
                {"speaker": "agent", "text": "Namaste.", "start_ms": 0},
                {"speaker": "caller", "text": "Get me a person.", "start_ms": 900},
            ],
            "note": note,
            "began_ms": 3000,
            "recording_so_far": call.session["recording_url"],
        },
    }
    call.session["manners"]["wait_to_open_ms"] = 9000
    phone = await stand.phone(key)
    await phone.until_agent_stops(limit_s=5)
    phone.say(0.8)
    await phone.until_agent_speaks()
    await phone.until_agent_stops()
    await phone.hang_up()
    report = await report_of(call)
    assert report["part"] == 1
    assert said_by(report, "agent") == [
        "Nobody is free just now. Shall we call you?",
        "Okay, at five.",
    ]
    told = [part["text"] for c in call.asked[0]["contents"] for part in c["parts"]]
    assert told[:2] == ["Namaste.", "Get me a person."] and note in told[-1]
    with wave.open(io.BytesIO(call.recording)) as whole:
        frames = whole.readframes(whole.getnframes())
        seconds = whole.getnframes() / 8000
    assert frames[: 4 * 8000] == b"" * 2 * 8000
    assert frames[4 * 8000 : 4 * 24000] == bytes(4 * 16000)
    ended, answered = (datetime.fromisoformat(report[k]) for k in ("ended_at", "answered_at"))
    assert abs(seconds - 3 - (ended - answered).total_seconds()) < 1


async def test_the_audio_so_far_is_never_replaced_by_the_end_alone(stand: Stand) -> None:
    key, call = stand.call("Nobody is free just now.")
    call.session |= {
        "part": 1,
        "came_back": {
            "note": "Nobody picked up.",
            "began_ms": 3000,
            "recording_so_far": "http://127.0.0.1:1/nobody-listens",
        },
    }
    phone = await stand.phone(key)
    await phone.until_agent_stops()
    await phone.hang_up()
    report = await report_of(call, limit_s=25)
    assert report["recorded"] is False and call.recording == b""


async def test_a_tool_that_answers_after_the_last_line_is_not_spoken_over_it(
    stand: Stand,
) -> None:
    key, call = with_tools(
        stand,
        Reply(calls=[("book_visit", {"day": "Friday"})]),
        "It is booked for Friday.",
        words=("come on friday",),
    )
    call.tool_wait_s = 2.5
    call.tool_answers["book_visit"] = {"status": "booked", "say": "Booked for Friday."}
    phone = await stand.phone(key)
    await phone.until_agent_stops()
    phone.say(0.6)
    while not call.tools:  # noqa: ASYNC110 - the double offers no event for it
        await asyncio.sleep(0.05)
    (live,) = stand.board.live
    await live.conductor.finish("shut_down", "trouble")
    await asyncio.wait_for(phone.closed.wait(), 20)
    report = await report_of(call)
    assert report["end_reason"] == "shut_down"
    sent = VoiceSession.model_validate(call.session)
    assert said_by(report, "agent") == [OPENING, line_for("trouble", sent)]


async def test_a_booking_that_finishes_late_is_told_without_being_asked_for(stand: Stand) -> None:
    key, call = with_tools(
        stand,
        Reply(calls=[("book_visit", {"day": "Friday"})]),
        "In the morning, then.",
        "Your visit is booked.",
        words=("come on friday", "in the morning please"),
    )
    call.tool_wait_s = 4.0
    phone = await stand.phone(key)
    await phone.until_agent_stops()
    phone.say(0.6)
    await asyncio.sleep(1.5)
    phone.say(0.6)
    await phone.until_agent_stops(quiet_s=3.0)
    await phone.hang_up()
    report = await report_of(call)
    assert said_by(report, "agent")[-1].endswith("Your visit is booked.")
    assert len(call.tools) == 1 and len(call.asked) == 3
