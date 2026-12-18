"""How the agent behaves on the line, on whole calls."""

from __future__ import annotations

import asyncio
import time

import pytest

from voice_worker_tests.conftest import OPENING, Stand, report_of, said_by
from voice_worker_tests.doubles import RATE, VOICE_CHARS_PER_S, Reply

LONG = (
    "We open at nine in the morning and close at six in the evening on every day of the week "
    "except the second Sunday of the month. "
)


@pytest.mark.parametrize("voice", ["sarvam", "cartesia"])
async def test_talking_over_the_agent_stops_it_and_both_remember_where(
    stand: Stand, voice: str
) -> None:
    key, call = stand.call(
        Reply([LONG]), "Yes, on Saturday too.", words=("your hours", "and on Saturday"), voice=voice
    )
    phone = await stand.phone(key)
    await phone.until_agent_stops()
    phone.say(0.6)
    reply_from = len(phone.received)
    await phone.until_agent_speaks()
    await asyncio.sleep(2.0)
    # Every turn tells the carrier to drop what it holds, so only the next one is the cut.
    before_cut, turns, call.two_words_at = time.monotonic(), len(phone.clears), 0.0
    phone.say(1.0)
    while len(phone.clears) == turns:
        await asyncio.sleep(0.01)
        assert time.monotonic() < before_cut + 4, "the agent was never stopped"
    # Counted from the second word: how long they take to hear is the double's and the machine's.
    assert 0 < time.monotonic() - call.two_words_at < 0.4
    await phone.until_agent_speaks()
    await phone.until_agent_stops()
    await phone.hang_up()
    report = await report_of(call)

    assert report["interruptions"] == 1
    cut = said_by(report, "agent")[1]
    assert LONG.startswith(cut) and cut != LONG.strip(), "only what was heard, in whole words"
    assert LONG[len(cut)] == " "
    heard_s = len(cut) / VOICE_CHARS_PER_S
    played_s = (phone.clears[turns] - reply_from) / (RATE * 2)
    assert abs(heard_s - played_s) < 1, "about as much as was played"
    # The model is told the same.
    assert [c["parts"][0]["text"] for c in call.asked[1]["contents"]][2:] == [
        cut,
        "and on Saturday",
    ]
    if voice == "cartesia":
        assert call.cancelled, "Cartesia stops making, and billing, the rest"


async def test_one_word_over_the_agent_does_not_stop_it(stand: Stand) -> None:
    key, call = stand.call(LONG, "Okay then.", words=("your hours", "okay"))
    phone = await stand.phone(key)
    await phone.until_agent_stops()
    phone.say(0.6)
    await phone.until_agent_speaks()
    await asyncio.sleep(1.5)
    phone.say(0.5)
    await phone.until_agent_stops()
    await asyncio.sleep(0.5)
    await phone.hang_up()
    report = await report_of(call)
    assert said_by(report, "agent") == [OPENING, LONG.strip()]
    assert said_by(report, "caller") == ["your hours", "okay"], "it is still in the transcript"
    assert report["interruptions"] == 0
    assert len(phone.clears) == 1, "only as the first turn began, with nothing playing"
    assert len(call.asked) == 1


async def test_a_short_answer_over_the_last_words_is_answered(stand: Stand) -> None:
    question = "We have it in red and in blue. Shall I keep one aside for you?"
    key, call = stand.call(question, "Done, it is kept aside.", words=("a bag", "yes"))
    phone = await stand.phone(key)
    await phone.until_agent_stops()
    phone.say(0.6)
    await phone.until_agent_speaks()
    await asyncio.sleep(len(question) / VOICE_CHARS_PER_S - 1.2)
    phone.say(0.4)
    await phone.until_agent_stops()
    await phone.hang_up()
    report = await report_of(call)
    assert said_by(report, "agent")[1:] == [question, "Done, it is kept aside."]
    assert call.asked[1]["contents"][-1]["parts"][0]["text"] == "yes"


async def test_the_opening_waits_for_whoever_picked_up(stand: Stand) -> None:
    key, call = stand.call(
        words=("hello",), direction="outbound", manners={"wait_to_open_ms": 5000}
    )
    phone = await stand.phone(key)
    await asyncio.sleep(1.0)
    assert not phone.received
    phone.say(0.5)
    await phone.until_agent_speaks(2.0)
    await phone.until_agent_stops()
    await phone.hang_up()
    report = await report_of(call)
    assert [t["text"] for t in report["turns"]] == ["hello", OPENING]
    assert not call.asked, "the opening answers the hello; the model does not"


async def test_the_opening_comes_anyway_when_nobody_speaks(stand: Stand) -> None:
    key, _ = stand.call(direction="outbound", manners={"wait_to_open_ms": 1500})
    phone = await stand.phone(key)
    await phone.until_agent_speaks(3.0)
    assert 1.4 < time.monotonic() - phone.connected_at < 2.3


async def test_a_hello_at_pick_up_does_not_take_the_openings_place(stand: Stand) -> None:
    """With every sound set to stop the agent, the strictest case."""
    key, call = stand.call("Fine.", words=("hello",), manners={"interrupt_words": 1})
    phone = await stand.phone(key)
    phone.say(0.25)
    await phone.until_agent_stops()
    await phone.hang_up()
    report = await report_of(call)
    assert said_by(report, "agent")[0] == OPENING


async def test_hangs_up_after_its_goodbye(stand: Stand) -> None:
    bye = Reply(["Thank you for calling. ", "Goodbye."], calls=[("end_call", {})])
    key, call = stand.call(bye, words=("that is all",))
    phone = await stand.phone(key)
    await phone.until_agent_stops()
    phone.say(0.6)
    await phone.until_agent_stops(quiet_s=0.4)
    said_at = phone.last_sound_at
    await asyncio.wait_for(phone.closed.wait(), 5)
    assert 1.0 < time.monotonic() - said_at < 3.0
    report = await report_of(call)
    assert report["end_reason"] == "agent_finished"
    assert said_by(report, "agent")[-1] == "Thank you for calling. Goodbye."
    assert len(call.asked) == 1, "the goodbye is said once"


async def test_a_model_that_hangs_up_twice_without_a_goodbye_is_not_asked_for_ever(
    stand: Stand,
) -> None:
    key, call = stand.call(
        *(Reply(calls=[("end_call", {})]) for _ in range(6)), words=("that is all",)
    )
    phone = await stand.phone(key)
    await phone.until_agent_stops()
    phone.say(0.6)
    await asyncio.wait_for(phone.closed.wait(), 10)
    report = await report_of(call)
    assert (report["end_reason"], report["cut_off"]) == ("agent_finished", False)
    assert len(call.asked) == 2, "asked once for the goodbye it left out"


async def test_a_caller_with_one_more_thing_keeps_the_line(stand: Stand) -> None:
    bye = Reply(["Thank you, goodbye."], calls=[("end_call", {})])
    key, call = stand.call(bye, "We are on Main Road.", words=("that is all", "wait where are you"))
    phone = await stand.phone(key)
    await phone.until_agent_stops()
    phone.say(0.6)
    await phone.until_agent_stops(quiet_s=0.4)
    phone.say(0.8)
    await phone.until_agent_stops()
    await asyncio.sleep(1.5)
    assert not phone.closed.is_set()
    await phone.hang_up()
    report = await report_of(call)
    assert said_by(report, "agent")[-1] == "We are on Main Road."
    assert report["end_reason"] == "caller_hung_up"


async def test_asks_after_a_silence_and_then_lets_go(stand: Stand) -> None:
    key, call = stand.call(
        manners={
            "nudge_after_s": 2,
            "nudge_count": 1,
            "nudge_phrase": "Are you still there?",
            "end_after_silence_s": 5,
        }
    )
    phone = await stand.phone(key)
    await phone.until_agent_stops()
    opened_until = phone.last_sound_at
    await phone.until_agent_speaks(4.0)
    assert 1.7 < time.monotonic() - opened_until < 2.8
    await asyncio.wait_for(phone.closed.wait(), 10)
    report = await report_of(call)
    assert report["end_reason"] == "silence"
    assert said_by(report, "agent") == [OPENING, "Are you still there?"]


async def test_one_filler_for_a_slow_answer_and_the_answer_after_it(stand: Stand) -> None:
    key, call = stand.call(
        Reply(["It is five hundred rupees."], wait_s=2.0),
        Reply(["Yes."], wait_s=0.1),
        words=("how much", "cash"),
        manners={"filler_lines": ["One moment."], "filler_after_ms": 700},
    )
    phone = await stand.phone(key)
    await phone.until_agent_stops()
    phone.say(0.6)
    await phone.until_agent_stops(quiet_s=1.5)
    phone.say(0.6)
    await phone.until_agent_stops()
    await phone.hang_up()
    report = await report_of(call)
    assert said_by(report, "agent") == [
        OPENING,
        "One moment. It is five hundred rupees.",
        "Yes.",
    ]
    slow, quick = report["timings"]
    assert slow["filler_first"] is True and slow["first_audio_ms"] < 1500
    assert slow["first_token_ms"] > slow["first_audio_ms"]
    assert quick["filler_first"] is False
    assert call.spoken.count("One moment. ") == 1
    assert report["spend"]["spoken_characters"] == sum(map(len, call.spoken))
    # It was never an answer, so the model is not shown it as one.
    last = [c["parts"][0]["text"] for c in call.asked[1]["contents"]]
    assert last == [OPENING, "how much", "It is five hundred rupees.", "cash"]


async def test_the_call_limit_ends_the_call_politely(stand: Stand) -> None:
    key, call = stand.call(manners={"max_call_seconds": 30})
    call.session["manners"]["max_call_seconds"] = 30
    phone = await stand.phone(key)
    await asyncio.wait_for(phone.closed.wait(), 40)
    report = await report_of(call)
    assert report["end_reason"] == "time_limit"
    assert len(said_by(report, "agent")) == 2
    assert time.monotonic() - phone.connected_at < 31


async def test_leaves_a_recorded_message_without_a_word(stand: Stand) -> None:
    key, call = stand.call(
        Reply(calls=[("voicemail_reached", {})]),
        words=("please leave a message after the tone",),
        direction="outbound",
        manners={"leave_on_voicemail": True, "wait_to_open_ms": 400},
    )
    phone = await stand.phone(key)
    await phone.until_agent_stops()
    phone.say(0.8)
    await asyncio.wait_for(phone.closed.wait(), 5)
    report = await report_of(call)
    assert report["end_reason"] == "voicemail"
    assert said_by(report, "agent") == [OPENING]


async def test_what_the_model_writes_is_cleaned_before_it_is_said(stand: Stand) -> None:
    key, call = stand.call(
        Reply(
            ["**Sure!** \N{SMILING FACE WITH SMILING EYES} See [our site](https://www.shop.in/). "]
        ),
        Reply(["Your id is 0b9f3d1e-6c1f-4f5e-9a51-0d7a3c1b2f4e. ", "Anything else?"]),
        words=("hello there", "my id please"),
    )
    phone = await stand.phone(key)
    for _ in range(2):
        await phone.until_agent_stops()
        phone.say(0.6)
    await phone.until_agent_stops()
    await phone.hang_up()
    report = await report_of(call)
    assert said_by(report, "agent")[1:] == ["Sure! See our site.", "Anything else?"]
