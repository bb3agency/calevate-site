"""Call mistakes stopped before the caller hears them, on whole calls, and what the caller waits
when the model has to be asked again.

The times are between our loop and local doubles: they show the order of things and that a limit
holds, not how long a real model takes."""

from __future__ import annotations

import asyncio
import time
from typing import Any

import pytest
from voice_worker.word_lists import use_lists_of
from whyb_shared import call_words, spoken_style
from whyb_shared.speech_stops import ReplyGate, SpeechWatch
from whyb_shared.spoken_guard import spoken_swapped
from whyb_shared.turn_checks import offers_more
from whyb_shared.voice_session import VoiceSession

from voice_worker_tests.conftest import OPENING, Stand, report_of, said_by, session_for
from voice_worker_tests.doubles import CallWorld, Reply
from voice_worker_tests.fake_carrier import FakePhone

PARKING = "There is free parking behind the shop."
#: What the agent says twice, and the new answer it gives when asked again.
ANSWER = "Shall I put your name down for a visit?"
WAIT = "One moment please."
ENGLISH = {"language": "en-IN"}
#: As the console ships: the other files' session has it all off.
ON = {"repeats": True, "steps": True, "wording": True, "guesses": True}


def stops(report: dict[str, Any]) -> dict[tuple[str, str], int]:
    return {(s["kind"], s["action"]): s["count"] for s in report["speech_stops"]}


def told(asked: dict[str, Any]) -> str:
    return str(asked["contents"][-1]["parts"][0]["text"])


async def _talk(phone: FakePhone, turns: int) -> None:
    for _ in range(turns):
        await phone.until_agent_stops()
        phone.say(0.6)


async def _repeated(
    stand: Stand, *second: Reply, last: str = "okay that is nice to know", **over: Any
) -> tuple[FakePhone, CallWorld, float]:
    """A call on which the agent says the same line twice. The phone, the call, and the longest the
    caller heard nothing from their last word to the first sound."""
    key, call = stand.call(
        PARKING,
        PARKING,
        *second,
        words=("I will come by car", last),
        speaking=ENGLISH,
        speech={**ON, **over.pop("speech", {})},
        manners={"filler_after_ms": 9000, "filler_lines": [WAIT, "Just a second."], **over},
    )
    phone = await stand.phone(key)
    await _talk(phone, 2)
    quiet_from = time.monotonic() + 0.6
    await phone.until_agent_speaks(8)
    return phone, call, time.monotonic() - quiet_from


async def test_a_line_said_before_is_not_said_again(stand: Stand) -> None:
    again = f"{PARKING} Shall I keep a place for you?"
    key, call = stand.call(
        PARKING, again, words=("I will come by car", "that is nice"), speaking=ENGLISH, speech=ON
    )
    phone = await stand.phone(key)
    await _talk(phone, 2)
    await phone.until_agent_stops()
    await phone.hang_up()
    report = await report_of(call)
    assert said_by(report, "agent") == [OPENING, PARKING, "Shall I keep a place for you?"]
    assert stops(report) == {("said_again", "dropped"): 1}
    assert PARKING not in " ".join(call.spoken[2:]), "the voice is never sent it, so nobody pays"
    # The model was asked again as the first sentence came, and that answer was not needed.
    assert report["second_answers_said"] == 0


async def test_with_the_switches_off_the_model_is_said_as_it_wrote(stand: Stand) -> None:
    off = {"repeats": False, "steps": False, "wording": False, "guesses": False}
    phone, call, _ = await _repeated(stand, speech=off)
    await phone.until_agent_stops()
    await phone.hang_up()
    report = await report_of(call)
    assert said_by(report, "agent") == [OPENING, PARKING, PARKING]
    assert report["speech_stops"] == [] and report["second_answers_asked"] == 0
    assert len(call.asked) == 2


async def test_another_answer_before_the_filler(stand: Stand) -> None:
    phone, call, gap = await _repeated(stand, Reply([ANSWER], wait_s=0.2))
    await phone.until_agent_stops()
    await phone.hang_up()
    report = await report_of(call)
    print(f"LONGEST GAP answer before the filler: {gap:.2f} s")
    assert said_by(report, "agent") == [OPENING, PARKING, ANSWER], "and no filler"
    assert stops(report) == {("said_again", "retried"): 1}
    assert (report["second_answers_asked"], report["second_answers_said"]) == (1, 1)
    # Asked with the reason last, after a conversation the cache already holds.
    first, second = call.asked[1]["contents"], call.asked[2]["contents"]
    assert second[: len(first)] == first
    assert PARKING in told(call.asked[2]) and "repeats what you already said" in told(call.asked[2])
    assert call.asked[2]["systemInstruction"] == call.asked[1]["systemInstruction"]
    assert call.asked[2]["tools"] == call.asked[1]["tools"], "declared, or the cache is lost"
    assert call.asked[2]["toolConfig"]["functionCallingConfig"]["mode"] == "NONE"
    # The report charges for it, outside what Pipecat's own services counted.
    assert report["side_spend"]["input_tokens"] == 1000


async def test_another_answer_after_the_filler(stand: Stand) -> None:
    phone, call, gap = await _repeated(stand, Reply([ANSWER], wait_s=1.5))
    await phone.until_agent_stops(quiet_s=1.2)
    await phone.hang_up()
    report = await report_of(call)
    print(f"LONGEST GAP answer after the filler: {gap:.2f} s to the filler")
    assert said_by(report, "agent") == [OPENING, PARKING, f"{WAIT} {ANSWER}"]
    assert gap < 1.4
    assert report["fillers"] == [WAIT], "so nobody takes it for how the agent opens"


async def test_another_answer_after_the_limit_is_not_waited_for(stand: Stand) -> None:
    limit = {"ask_again_limit_ms": 900, "ask_again_filler_ms": 400}
    phone, call, gap = await _repeated(stand, Reply([ANSWER], wait_s=2.5), speech=limit)
    await phone.until_agent_stops(quiet_s=2.0)
    await phone.hang_up()
    report = await report_of(call)
    print(f"LONGEST GAP answer after the limit: {gap:.2f} s to the filler")
    assert said_by(report, "agent") == [OPENING, PARKING, f"{WAIT} {PARKING}"]
    assert report["second_answers_said"] == 0 and report["speech_stops"] == []
    assert len(call.asked) == 3, "and never asked a third time"


async def test_a_second_answer_no_better_than_the_first_is_not_asked_for_again(
    stand: Stand,
) -> None:
    phone, call, _ = await _repeated(stand, Reply([PARKING]))
    await phone.until_agent_stops()
    await phone.hang_up()
    report = await report_of(call)
    assert said_by(report, "agent") == [OPENING, PARKING, PARKING]
    assert len(call.asked) == 3


async def test_a_model_that_fails_the_second_time_costs_nothing(stand: Stand) -> None:
    phone, call, _ = await _repeated(stand, Reply(status=503))
    await phone.until_agent_stops()
    await phone.hang_up()
    report = await report_of(call)
    assert said_by(report, "agent") == [OPENING, PARKING, PARKING]
    assert report["failed_provider"] == ""


async def test_a_caller_who_speaks_meanwhile_is_answered_and_both_are_dropped(
    stand: Stand,
) -> None:
    key, call = stand.call(
        PARKING,
        PARKING,
        # Given up before a word of it, the double keeps it for the next question.
        Reply([ANSWER], wait_s=1.8),
        words=("I will come by car", "okay that is nice to know", "when do you close"),
        speaking=ENGLISH,
        speech={**ON, "ask_again_limit_ms": 3000, "ask_again_filler_ms": 3000},
    )
    phone = await stand.phone(key)
    await _talk(phone, 2)
    await asyncio.sleep(1.4)
    phone.say(0.8)
    quiet_from = time.monotonic()
    await phone.until_agent_speaks(5)
    print(f"LONGEST GAP caller speaks meanwhile: {time.monotonic() - quiet_from - 0.8:.2f} s")
    await phone.until_agent_stops(quiet_s=1.0)
    await phone.hang_up()
    report = await report_of(call)
    assert said_by(report, "agent") == [OPENING, PARKING, ANSWER]
    assert len(call.asked) == 4 and told(call.asked[3]) == "when do you close"
    assert (report["second_answers_asked"], report["second_answers_said"]) == (1, 0)


@pytest.mark.parametrize("last", ["say that again please", "what?", "where do I park"])
async def test_a_repeat_the_caller_asked_for_is_said(stand: Stand, last: str) -> None:
    phone, call, gap = await _repeated(stand, last=last)
    await phone.until_agent_stops()
    await phone.hang_up()
    report = await report_of(call)
    print(f"LONGEST GAP caller asked for it ({last}): {gap:.2f} s")
    assert said_by(report, "agent") == [OPENING, PARKING, PARKING]
    assert len(call.asked) == 2, "the model is not asked again"


async def test_one_filler_on_file_is_not_said_twice_running(stand: Stand) -> None:
    key, call = stand.call(
        PARKING,
        PARKING,
        Reply([ANSWER], wait_s=1.0),
        ANSWER,
        Reply(["The visit is free."], wait_s=1.0),
        words=("I will come by car", "that is nice to know", "let me think about it"),
        speaking=ENGLISH,
        speech={**ON, "ask_again_filler_ms": 300},
        manners={"filler_after_ms": 9000, "filler_lines": [WAIT]},
    )
    phone = await stand.phone(key)
    await _talk(phone, 3)
    await phone.until_agent_stops(quiet_s=1.5)
    await phone.hang_up()
    report = await report_of(call)
    spoken = " ".join(said_by(report, "agent"))
    assert report["second_answers_asked"] == 2
    assert spoken.count(WAIT) == 1


async def test_a_goodbye_held_back_is_said_before_the_line_closes(stand: Stand) -> None:
    """The model may hang up on a caller who was still asking, and never without a word."""
    key, call = stand.call(
        Reply(["We open at nine. ", "Goodbye."], calls=[("end_call", {})]),
        words=("when do you open",),
        speaking=ENGLISH,
        speech=ON,
    )
    phone = await stand.phone(key)
    await _talk(phone, 1)
    await asyncio.wait_for(phone.closed.wait(), 10)
    report = await report_of(call)
    assert said_by(report, "agent")[-1] == "We open at nine. Goodbye."


async def test_the_next_step_waits_and_the_model_is_told_which_one_is_open(stand: Stand) -> None:
    step = {"action": "Tap Register", "wait_for": "The form is open"}
    key, call = stand.call(
        "Hold the phone in front of you please.",
        "Tap Register. Now type your name in the box.",
        "What do you see now?",
        words=("my phone is here", "I see it there", "okay"),
        speaking=ENGLISH,
        speech={**ON, "steps_waiting": [step]},
    )
    phone = await stand.phone(key)
    await _talk(phone, 3)
    await phone.until_agent_stops()
    await phone.hang_up()
    report = await report_of(call)
    assert said_by(report, "agent")[2] == "Tap Register.", "one thing to do, and then they do it"
    assert stops(report)["several_actions", "dropped"] == 1
    note = told(call.asked[2])
    assert note.startswith("For this reply only: They are on this step: Tap Register.")
    assert "ask what they see" in note and len(note) <= 320
    assert stops(report)["moved_on_unconfirmed", "noted"] == 1
    # Said of that turn alone: the conversation does not hold it.
    assert all("For this reply only" not in turn["text"] for turn in report["turns"])


async def test_a_bare_reaction_is_followed_by_the_next_thing(stand: Stand) -> None:
    key, call = stand.call("Okay.", ANSWER, words=("my name is Ravi",), speaking=ENGLISH, speech=ON)
    phone = await stand.phone(key)
    await _talk(phone, 1)
    await phone.until_agent_stops(quiet_s=1.0)
    await phone.hang_up()
    report = await report_of(call)
    assert said_by(report, "agent") == [OPENING, f"Okay. {ANSWER}"]
    assert stops(report) == {("stalled", "retried"): 1}


async def test_a_check_that_breaks_costs_no_words(
    stand: Stand, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_: Any, **__: Any) -> Any:
        raise RuntimeError("a list nobody expected")

    monkeypatch.setattr(SpeechWatch, "note", broken)
    monkeypatch.setattr(ReplyGate, "_judge", broken)
    monkeypatch.setattr(SpeechWatch, "reply_over", broken)
    key, call = stand.call(PARKING, words=("I will come by car",), speaking=ENGLISH, speech=ON)
    phone = await stand.phone(key)
    await _talk(phone, 1)
    await phone.until_agent_stops()
    await phone.hang_up()
    assert said_by(await report_of(call), "agent") == [OPENING, PARKING]


# -- the founder's lists --------------------------------------------------------------------


@pytest.fixture
def own_lists() -> Any:
    yield
    use_lists_of(_session())
    spoken_style._swaps.clear()
    spoken_style._table.cache_clear()


def _session(**over: Any) -> VoiceSession:
    sent = session_for("lists", "http://127.0.0.1:1", edited_words={}, **over)
    return VoiceSession.model_validate(sent)


@pytest.mark.usefixtures("own_lists")
def test_a_swap_added_or_retired_on_the_console_is_used_from_the_next_call() -> None:
    assert spoken_swapped("Kindly zzqword it.", "te-IN") == "Kindly zzqword it."
    shipped = list(spoken_style.style_for("te-IN").speech_swaps)  # type: ignore[union-attr]
    use_lists_of(_session(speech_swaps={"te-IN": [*shipped, ("zzqword", "send")]}))
    assert spoken_swapped("Kindly zzqword it.", "te-IN") == "Kindly send it."
    use_lists_of(_session(speech_swaps={"te-IN": shipped}))
    assert spoken_swapped("Kindly zzqword it.", "te-IN") == "Kindly zzqword it."
    use_lists_of(_session(speech_swaps={"te-IN": []}))
    assert spoken_style.style_for("te-IN").speech_swaps == ()  # type: ignore[union-attr]


@pytest.mark.usefixtures("own_lists")
def test_a_call_that_brings_no_list_keeps_the_image_s_own() -> None:
    """An API from before the marks sends every swap in `word_swaps`, the wrong ones among them."""
    use_lists_of(_session(word_swaps={"te-IN": [("zzqword", "send")]}))
    style = spoken_style.style_for("te-IN")
    assert style is not None and len(style.speech_swaps) > 50
    assert spoken_swapped("Kindly zzqword it.", "te-IN") == "Kindly zzqword it."


@pytest.mark.usefixtures("own_lists")
def test_an_edited_word_list_reaches_the_checks_and_an_older_api_leaves_them() -> None:
    assert not offers_more("Zzqmore for you?")
    edited = {"turn_checks._OFFERS_MORE": "zzqmore"}
    sent = _session().model_copy(update={"edited_words": edited})
    use_lists_of(sent)
    assert offers_more("Zzqmore for you?")
    built = call_words.generation()
    use_lists_of(sent)
    assert call_words.generation() == built, "the same lists cost nothing"
    use_lists_of(sent.model_copy(update={"edited_words": None}))
    assert offers_more("Zzqmore for you?")
    use_lists_of(sent.model_copy(update={"edited_words": {}}))
    assert not offers_more("Zzqmore for you?") and offers_more("Anything else for you?")
