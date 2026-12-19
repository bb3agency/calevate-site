"""What passes before the agent's first word and before its answers: what is timed, and what no
longer holds it up."""

from __future__ import annotations

import asyncio
import base64
from typing import Any

import pytest
from pipecat.audio import g711
from voice_worker.api_client import ApiClient

from voice_worker_tests.conftest import OPENING, Stand, report_of, said_by, worker_settings
from voice_worker_tests.doubles import CallWorld, Reply, tone
from voice_worker_tests.fake_carrier import FakePhone


def opening_sound(seconds: float = 3.0, **over: Any) -> dict[str, Any]:
    return {
        "text": OPENING,
        "language": "te-IN",
        "encoding": "mulaw",
        "sample_rate": 8000,
        "sound": base64.b64encode(g711.pcm_to_ulaw(tone(seconds, hertz=700))).decode(),
        **over,
    }


async def _opened_then_gone(stand: Stand, key: str, call: CallWorld) -> dict[str, Any]:
    phone = await stand.phone(key)
    await phone.until_agent_stops()
    await phone.hang_up()
    return await report_of(call)


# -- what is timed ---------------------------------------------------------------------------


async def test_every_step_before_the_first_word_is_reported(stand: Stand) -> None:
    key, call = stand.call()
    call.open_wait_s = 0.5
    report = await _opened_then_gone(stand, key, call)
    first = report["first_word"]
    assert first["process_ms"] > 0
    assert first["opened_ms"] - first["asked_ms"] >= 500
    assert first["asked_ms"] <= first["opened_ms"] <= first["ready_ms"] < first["first_sound_ms"]
    assert first["first_sound_ms"] < 2500
    assert (first["held"], first["made_ahead"]) == (False, False)


async def test_a_call_that_waits_for_hello_says_its_first_word_was_held(stand: Stand) -> None:
    key, call = stand.call(direction="outbound", manners={"wait_to_open_ms": 1200})
    first = (await _opened_then_gone(stand, key, call))["first_word"]
    assert first["held"] is True
    assert first["first_sound_ms"] - first["ready_ms"] >= 1100


async def test_a_caller_who_came_back_has_no_first_word(stand: Stand) -> None:
    key, call = stand.call(part=1)
    assert (await _opened_then_gone(stand, key, call))["first_word"] is None


# -- the sockets open beside the call ---------------------------------------------------------


async def test_a_slow_spare_voice_does_not_hold_the_opening_back(stand: Stand) -> None:
    key, call = stand.call(voice="cartesia")
    call.speech_open_wait_s = 2.5
    report = await _opened_then_gone(stand, key, call)
    assert said_by(report, "agent") == [OPENING]
    assert report["first_word"]["first_sound_ms"] < 1500
    assert report["failed_provider"] == ""


@pytest.mark.parametrize("voice", ["sarvam", "cartesia"])
async def test_the_opening_waits_for_its_own_voice_and_is_said_once(
    stand: Stand, voice: str
) -> None:
    key, call = stand.call(voice=voice)
    call.speech_open_wait_s = call.studio_open_wait_s = 0.8
    report = await _opened_then_gone(stand, key, call)
    assert [text.strip() for text in call.spoken] == [OPENING]
    assert report["first_word"]["ready_ms"] < 800 <= report["first_word"]["first_sound_ms"]


async def test_what_is_said_before_the_hearing_is_open_is_heard(stand: Stand) -> None:
    key, call = stand.call(
        "We close at six.", words=("when do you close",), opening=opening_sound(0.9)
    )
    call.session["first_words"] = call.session["opening"]["text"] = "Hello, the shop here."
    call.hearing_open_wait_s = 1.6
    phone = await stand.phone(key)
    await phone.until_agent_speaks()
    phone.say(1.0)
    await phone.until_agent_stops(quiet_s=1.5)
    await phone.hang_up()
    report = await report_of(call)
    assert said_by(report, "caller") == ["when do you close"]
    assert said_by(report, "agent")[-1] == "We close at six."


async def test_our_api_is_reached_over_one_connection_by_every_call_of_the_process() -> None:
    cfg = worker_settings("http://api.test")
    one, two = ApiClient(cfg), ApiClient(cfg)
    kept = one._http
    await one.aclose()
    assert two._http is kept and not kept.is_closed
    await kept.aclose()
    assert two._http is not kept, "a closed one is replaced"


# -- the opening made ahead ------------------------------------------------------------------


async def _with_opening(
    stand: Stand, *replies: str, words: tuple[str, ...] = (), **session: Any
) -> tuple[FakePhone, CallWorld]:
    key, call = stand.call(*replies, words=words, **{"opening": opening_sound(), **session})
    return await stand.phone(key), call


@pytest.mark.parametrize("voice", ["sarvam", "cartesia", "gnani"])
async def test_the_opening_is_played_as_it_was_made(stand: Stand, voice: str) -> None:
    phone, call = await _with_opening(
        stand, "We close at six.", words=("when do you close",), voice=voice
    )
    call.speech_open_wait_s = call.studio_open_wait_s = call.gnani_open_wait_s = 1.0
    await phone.until_agent_stops()
    assert call.spoken == [], "no voice is asked for it"
    assert phone.heard_seconds == pytest.approx(3.0, abs=0.1)
    phone.say(1.0)
    await phone.until_agent_stops()
    await phone.hang_up()
    report = await report_of(call)
    assert said_by(report, "agent") == [OPENING, "We close at six."]
    assert report["first_word"]["made_ahead"] is True
    assert report["first_word"]["first_sound_ms"] < 800, "before the voice's socket was open"
    asked = [(c["role"], c["parts"][0]["text"]) for c in call.asked[0]["contents"]]
    assert asked == [("model", OPENING), ("user", "when do you close")]
    if voice != "gnani":
        assert report["spend"]["spoken_characters"] == sum(map(len, call.spoken))
    assert OPENING not in " ".join(call.spoken)
    assert report["recorded"] is True and len(call.recording) > 0


async def test_an_opening_made_ahead_is_cut_where_the_caller_cut_it(stand: Stand) -> None:
    phone, call = await _with_opening(
        stand, "Yes, tell me.", words=("wait I have a question",), opening=opening_sound(6.0)
    )
    await phone.until_agent_speaks()
    phone.say(1.2)
    await phone.until_agent_stops(quiet_s=1.5)
    await phone.hang_up()
    report = await report_of(call)
    opening, answer = said_by(report, "agent")
    assert answer == "Yes, tell me."
    assert opening and opening != OPENING and OPENING.startswith(opening)
    assert report["interruptions"] == 1 and len(phone.clears) == 1
    assert phone.heard_seconds < 5.0


@pytest.mark.parametrize(
    "wrong",
    [
        {"text": "Hello, this was the opening last week."},
        {"language": "hi-IN"},
        {"encoding": "opus"},
        {"sample_rate": 16000},
        {"sound": "not base64!"},
        {"sound": ""},
        opening_sound(0.2),
    ],
    ids=["words", "language", "encoding", "rate", "not-base64", "empty", "cut-short"],
)
async def test_a_sound_that_is_not_this_opening_is_spoken_live(
    stand: Stand, wrong: dict[str, Any]
) -> None:
    phone, call = await _with_opening(stand, opening={**opening_sound(), **wrong})
    await phone.until_agent_stops()
    await phone.hang_up()
    report = await report_of(call)
    assert [text.strip() for text in call.spoken] == [OPENING]
    assert said_by(report, "agent") == [OPENING]
    assert report["first_word"]["made_ahead"] is False
    assert report["first_word"]["first_sound_ms"] < 1500, "with no gap for the caller to hear"


@pytest.mark.parametrize("who", ["conversation", "voicemail"])
async def test_a_mailbox_hears_no_opening_made_ahead(stand: Stand, who: str) -> None:
    phone, call = await _with_opening(
        stand,
        words=("hello who is this",),
        direction="outbound",
        manners={"leave_on_voicemail": True},
    )
    call.machine.append(who)
    phone.say(1.0)
    if who == "conversation":
        await phone.until_agent_stops()
        await phone.hang_up()
    report = await report_of(call)
    assert report["answered_by"] == ("person" if who == "conversation" else "machine")
    said = " ".join(said_by(report, "agent"))
    assert said.startswith(OPENING) if who == "conversation" else said == ""
    assert (phone.heard_seconds > 2.5) is (who == "conversation")


# -- asking before the recogniser's pause is over -----------------------------------------------


async def _asked(stand: Stand, quiet_ms: int) -> dict[str, int]:
    key, call = stand.call(
        Reply(["We close at six."], wait_s=0.9),
        words=("when do you close",),
        turn_taking={"ask_after_quiet_ms": quiet_ms},
        hearing={"silence_ms": 400},
    )
    call.final_wait_s = 0.5
    phone = await stand.phone(key)
    await phone.until_agent_stops()
    phone.say(1.0)
    await phone.until_agent_stops(quiet_s=1.2)
    await phone.hang_up()
    report = await report_of(call)
    assert said_by(report, "agent") == [OPENING, "We close at six."]
    assert said_by(report, "caller") == ["when do you close"]
    assert len(call.asked) == 1, "the same words are asked about once"
    timing: dict[str, int] = report["timings"][0]
    return timing


async def test_the_model_is_asked_once_the_line_is_quiet(stand: Stand) -> None:
    at_the_pause, sooner = await _asked(stand, 0), await _asked(stand, 120)
    assert at_the_pause["asked_ms"] >= 380
    assert sooner["asked_ms"] < 300
    assert at_the_pause["answer_audio_ms"] - sooner["answer_audio_ms"] > 130


async def test_words_that_come_after_the_question_was_asked_are_asked_about_instead(
    stand: Stand,
) -> None:
    key, call = stand.call(
        Reply(["Yes, on Sunday."], wait_s=0.6),
        words=("are you open on Sunday",),
        turn_taking={"ask_after_quiet_ms": 120},
    )
    call.partial_words, call.late_words = "are you open", "are you open on Sunday"
    call.final_wait_s = 0.7
    phone = await stand.phone(key)
    await phone.until_agent_stops()
    phone.say(1.2)
    await phone.until_agent_stops()
    await phone.hang_up()
    report = await report_of(call)
    assert said_by(report, "agent")[1:] == ["Yes, on Sunday."]
    asked = [c["contents"][-1]["parts"][0]["text"] for c in call.asked]
    assert asked == ["are you open", "are you open on Sunday"]
    timing = report["timings"][0]
    assert timing["asked_ms"] + 300 < timing["heard_ms"], "before the final words"


async def test_a_caller_who_goes_on_is_answered_once(stand: Stand) -> None:
    key, call = stand.call(
        Reply(["Booked for Sunday at five."], wait_s=0.5),
        words=("book me for Sunday at five",),
        turn_taking={"ask_after_quiet_ms": 120},
        hearing={"silence_ms": 500},
    )
    call.partial_words = "book me for Sunday"
    phone = await stand.phone(key)
    await phone.until_agent_stops()
    phone.say(1.0)
    await asyncio.sleep(1.3)
    call.partial_words = ""
    phone.say(1.0)
    await phone.until_agent_stops()
    await phone.hang_up()
    report = await report_of(call)
    assert said_by(report, "agent")[1:] == ["Booked for Sunday at five."]
    asked = [c["contents"][-1]["parts"][0]["text"] for c in call.asked]
    assert asked == ["book me for Sunday", "book me for Sunday at five"]
    assert len(report["timings"]) == 1
