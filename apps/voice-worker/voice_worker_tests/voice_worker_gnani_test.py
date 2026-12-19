"""The Gnani voice on a whole call: what the caller hears when it works, when it is cut off, and
when it fails in each of the ways it can. The two voices of the doubles have different pitches, so
who spoke is read from the sound itself."""

from __future__ import annotations

import asyncio
import time
from itertools import pairwise
from typing import Any

import numpy as np
import pytest
from voice_worker.gnani import left_to_say
from voice_worker.providers import build_voice, last_words
from voice_worker.voice_links import GnaniLink, VoiceLostError
from whyb_shared import voice_lines
from whyb_shared.voice_session import VoiceSession

from voice_worker_tests.conftest import OPENING, Stand, report_of, said_by, worker_settings
from voice_worker_tests.doubles import (
    GNANI_HERTZ,
    RATE,
    SARVAM_HERTZ,
    VOICE_CHARS_PER_S,
    CallWorld,
    Reply,
)
from voice_worker_tests.fake_carrier import FakePhone

TROUBLE = voice_lines.said("trouble", "te-IN").text
FIRST = "We are open from nine to six on every day of the week."
SECOND = "You can also come in on Sunday morning."
_WINDOW = RATE // 50


def who_spoke(sound: bytes) -> list[str]:
    """The voices in `sound`, in order, each named once for as long as it went on."""
    samples = np.frombuffer(bytes(sound), dtype=np.int16).astype(np.int32)
    heard: list[str] = []
    for at in range(0, len(samples) - _WINDOW, _WINDOW):
        window = samples[at : at + _WINDOW]
        if np.abs(window).max() < 2000:
            continue
        hertz = np.count_nonzero(np.diff(np.signbit(window))) * 25
        name = min(
            (SARVAM_HERTZ, "sarvam"), (GNANI_HERTZ, "gnani"), key=lambda v: abs(v[0] - hertz)
        )
        if not heard or heard[-1] != name[1]:
            heard.append(name[1])
    # One window across the change from one voice to the other is neither.
    return heard


def seconds_of(text: str) -> float:
    return len(text) / VOICE_CHARS_PER_S


async def answered(
    stand: Stand, *replies: Reply | str, **session: Any
) -> tuple[CallWorld, FakePhone]:
    """A call whose opening has been said."""
    key, call = stand.call(*replies, words=("when are you open",), voice="gnani", **session)
    phone = await stand.phone(key)
    await phone.until_agent_stops()
    return call, phone


async def ask(phone: FakePhone) -> tuple[float, bytes]:
    """Ask the one question: how long the answer took, and the whole sound of it."""
    phone.say(0.6)
    before = len(phone.received)
    asked = time.monotonic()
    await phone.until_agent_speaks()
    took = time.monotonic() - asked
    await phone.until_agent_stops()
    return took, bytes(phone.received[before:])


async def over(call: CallWorld, phone: FakePhone) -> dict[str, Any]:
    await phone.hang_up()
    return await report_of(call)


# -- working --------------------------------------------------


async def test_a_reply_is_spoken_a_sentence_at_a_time_with_no_gap_between(stand: Stand) -> None:
    call, phone = await answered(stand, Reply([f"{FIRST} {SECOND}"]))
    before = len(phone.arrivals)
    _, sound = await ask(phone)
    report = await over(call, phone)
    assert [asked["text"] for asked in call.gnani_asked] == [OPENING, FIRST, SECOND]
    assert call.gnani_overlaps == 0, "one request at a time"
    assert call.gnani_sockets == 1
    asked = call.gnani_asked[1]
    assert (asked["voice"], asked["model"], asked["language"]) == (
        "Lakshmi",
        "timbre-v3.0",
        "te-IN",
    )
    assert asked["speed"] == 1.2, "1.1 is refused by this model"
    assert asked["audio_config"]["container"] == "raw"
    assert asked["audio_config"]["sample_rate"] == RATE
    assert who_spoke(sound) == ["gnani"]
    arrivals = phone.arrivals[before:]
    assert max(b - a for a, b in pairwise(arrivals)) < 0.25
    assert said_by(report, "agent") == [OPENING, f"{FIRST} {SECOND}"]
    characters = len(OPENING) + len(FIRST) + len(SECOND)
    assert report["spend"]["spoken_characters"] == characters
    assert report["service_spend"]["spoken_characters"] == characters
    assert report["spend"]["stand_in_characters"] == 0
    assert report["stand_in_why"] == "" and report["failed_provider"] == ""


async def test_the_silence_its_sound_begins_with_is_not_played(stand: Stand) -> None:
    key, call = stand.call(voice="gnani")
    call.gnani_lead_in_s = 0.6
    phone = await stand.phone(key)
    await phone.until_agent_stops()
    assert phone.heard_seconds < seconds_of(OPENING) + 0.3
    assert (await over(call, phone))["stand_in_why"] == ""


# -- the caller cuts in --------------------------------------------------


async def test_what_was_cut_off_is_never_heard_in_the_next_reply(stand: Stand) -> None:
    long = "This is a long answer that goes on and on about all our opening hours in every season."
    key, call = stand.call(
        Reply([long]), SECOND, words=("when are you open", "only sunday please"), voice="gnani"
    )
    phone = await stand.phone(key)
    await phone.until_agent_stops()
    # Slow enough that the request is unfinished when the caller speaks over it.
    phone.say(0.6)
    await phone.until_agent_speaks()
    cut_at = time.monotonic()
    phone.say(1.0)
    while not phone.clears:  # noqa: ASYNC110 - the phone counts, it does not signal
        await asyncio.sleep(0.01)
    while len(call.gnani_asked) < 3:  # noqa: ASYNC110 - the double counts, it does not signal
        await asyncio.sleep(0.01)
    before = len(phone.received)
    await phone.until_agent_stops()
    heard = len(phone.received) - before
    report = await over(call, phone)
    assert call.gnani_asked[-1]["text"] == SECOND
    assert call.gnani_sockets == 2, "the socket with the unfinished request was given up"
    assert call.gnani_opened_at[1] < call.gnani_asked_at[-1], "open before it was needed"
    assert call.gnani_opened_at[1] - cut_at < 1.5
    assert heard / (RATE * 2) < seconds_of(SECOND) + 0.3, "and nothing of the one before"
    assert who_spoke(bytes(phone.received[before:])) == ["gnani"]
    assert report["stand_in_why"] == "" and report["interruptions"] == 1
    assert said_by(report, "agent")[-1] == SECOND


async def test_a_caller_who_cuts_in_after_the_sound_was_made_costs_no_socket(
    stand: Stand,
) -> None:
    """The doubles make sound faster than it is heard, as the real voices do: a sentence is all
    here while most of it is still to be played, and nothing is left to drop."""
    key, call = stand.call(
        FIRST, SECOND, words=("when are you open", "only sunday please"), voice="gnani"
    )
    phone = await stand.phone(key)
    await phone.until_agent_stops()
    phone.say(0.6)
    await phone.until_agent_speaks()
    await asyncio.sleep(seconds_of(FIRST) * 0.75)
    phone.say(0.8)
    await phone.until_agent_stops()
    await over(call, phone)
    assert phone.clears and call.gnani_sockets == 1


# -- failing --------------------------------------------------


@pytest.mark.parametrize(("status", "why"), [(401, "key"), (429, "busy"), (503, "refused")])
async def test_a_socket_refused_at_the_start_leaves_the_call_to_the_stand_in(
    stand: Stand, status: int, why: str
) -> None:
    key, call = stand.call(FIRST, words=("when are you open",), voice="gnani")
    call.gnani_refuses.extend([status] * 20)
    phone = await stand.phone(key)
    await phone.until_agent_speaks(2.0)
    await phone.until_agent_stops()
    _, sound = await ask(phone)
    report = await over(call, phone)
    assert who_spoke(bytes(phone.received)) == ["sarvam"] == who_spoke(sound)
    assert said_by(report, "agent") == [OPENING, FIRST]
    assert call.spoken == [OPENING, FIRST]
    assert report["stand_in_why"] == why and report["failed_provider"] == ""
    assert report["end_reason"] == "caller_hung_up"
    assert report["spend"]["spoken_characters"] == 0
    assert report["spend"]["stand_in_characters"] == len(OPENING) + len(FIRST)
    assert report["service_spend"]["stand_in_characters"] == len(OPENING) + len(FIRST)


@pytest.mark.parametrize("how", ["slow", "silent", "error"])
async def test_a_sentence_with_no_sound_is_said_once_by_the_stand_in(
    stand: Stand, how: str
) -> None:
    call, phone = await answered(stand, Reply([f"{FIRST} {SECOND}"]), loop={"first_sound_ms": 600})
    if how == "error":
        call.gnani_errors = 1
    else:
        # Late: its sound comes after the stand-in has begun, and must not be heard.
        call.gnani_waits.append(1.0 if how == "slow" else None)
    took, sound = await ask(phone)
    report = await over(call, phone)
    assert who_spoke(sound) == ["sarvam"], "never both, and the call stays with the stand-in"
    assert call.spoken == [FIRST, SECOND], "each once"
    assert len(sound) / (RATE * 2) == pytest.approx(seconds_of(FIRST) + seconds_of(SECOND), abs=0.4)
    assert said_by(report, "agent") == [OPENING, f"{FIRST} {SECOND}"]
    assert report["stand_in_why"] == ("error" if how == "error" else "slow")
    # What Gnani was sent is its charge, and what the stand-in was sent is the other's.
    assert report["spend"]["spoken_characters"] == len(OPENING) + len(FIRST)
    assert report["spend"]["stand_in_characters"] == len(FIRST) + len(SECOND)
    assert took < 4


async def test_a_socket_lost_in_the_middle_of_a_sentence_loses_none_of_it(stand: Stand) -> None:
    call, phone = await answered(stand, FIRST)
    call.gnani_drops.append(1.0)
    _, sound = await ask(phone)
    report = await over(call, phone)
    assert who_spoke(sound) == ["gnani", "sarvam"]
    (rest,) = call.spoken
    assert FIRST.endswith(rest) and 0 < len(rest) < len(FIRST)
    assert said_by(report, "agent") == [OPENING, FIRST], "written down once"
    assert report["stand_in_why"] == "lost"


async def test_a_late_sentence_costs_nothing_while_the_last_one_is_still_heard(
    stand: Stand,
) -> None:
    long = f"{FIRST} {FIRST}".replace(". We", " and we")
    call, phone = await answered(stand, Reply([f"{long} {SECOND}"]), loop={"first_sound_ms": 500})
    # The second sentence is slower than the limit, and still in time for the end of the first.
    call.gnani_waits.extend([0.0, 1.2])
    _, sound = await ask(phone)
    report = await over(call, phone)
    assert who_spoke(sound) == ["gnani"] and report["stand_in_why"] == ""


async def test_a_stand_in_that_fails_gives_the_call_back(stand: Stand) -> None:
    key, call = stand.call(
        FIRST, SECOND, words=("when are you open", "only sunday please"), voice="gnani"
    )
    phone = await stand.phone(key)
    await phone.until_agent_stops()
    call.gnani_errors = 1
    _, first = await ask(phone)
    call.drop_speech = 1
    _, second = await ask(phone)
    report = await over(call, phone)
    assert (who_spoke(first), who_spoke(second)) == (["sarvam"], ["gnani"])
    assert said_by(report, "agent") == [OPENING, FIRST, SECOND]
    assert report["failed_provider"] == ""


async def test_neither_voice_can_speak_and_the_last_line_is_still_said(stand: Stand) -> None:
    key, call = stand.call(voice="gnani")
    call.gnani_refuses.extend([503] * 20)
    call.refuse_speech = True
    phone = await stand.phone(key)
    await asyncio.wait_for(phone.closed.wait(), 25)
    report = await report_of(call)
    assert (report["end_reason"], report["failed_provider"]) == ("provider_failed", "speaking")
    assert report["failure_category"] == "authentication", "what stopped the stand-in"
    assert report["stand_in_why"] == "refused", "and what stopped the agent's own voice"
    assert call.spoken_http == [TROUBLE] and who_spoke(bytes(phone.received)) == ["sarvam"]


async def test_with_the_stand_in_switched_off_it_is_tried_once_more_itself(stand: Stand) -> None:
    call, phone = await answered(stand, FIRST, loop={"voice_failover": False})
    call.gnani_errors = 1
    _, sound = await ask(phone)
    report = await over(call, phone)
    assert who_spoke(sound) == ["gnani"] and not call.speech_sockets
    assert said_by(report, "agent") == [OPENING, FIRST]
    assert report["stand_in_why"] == ""


async def test_the_call_over_the_accounts_limit_speaks_with_the_stand_in(stand: Stand) -> None:
    stand.world.gnani_limit = 1
    _, first = await answered(stand, FIRST)
    second, phone = await answered(stand, FIRST)
    assert who_spoke(bytes(first.received)) == ["gnani"]
    assert who_spoke(bytes(phone.received)) == ["sarvam"]
    assert (await over(second, phone))["stand_in_why"] == "busy"


async def test_the_place_in_the_accounts_limit_is_given_back(stand: Stand) -> None:
    """When the call ends, and when it has moved to the stand-in."""
    call, phone = await answered(stand, FIRST)
    assert stand.world.gnani_open == 1
    call.gnani_errors = 1
    await ask(phone)
    await asyncio.sleep(0.3)
    assert stand.world.gnani_open == 0
    await over(call, phone)
    call, phone = await answered(stand, FIRST)
    await over(call, phone)
    await asyncio.sleep(0.3)
    assert stand.world.gnani_open == 0


# -- the parts --------------------------------------------------


def _link(stand: Stand, key: str) -> GnaniLink:
    return GnaniLink(
        f"{stand.doubles.replace('http', 'ws')}/gnani-speech",
        f"key-{key}",
        None,
        model="timbre-v2.5",
        voice="Suhana",
        speed=None,
        sample_rate=RATE,
    )


async def _all_of(link: GnaniLink, text: str, *, within_s: float = 2.0) -> bytes:
    by = time.monotonic() + within_s
    until = asyncio.get_running_loop().time() + (by - time.monotonic())

    async def sent() -> None: ...

    return b"".join([s async for s in link.say(text, "te-IN", by=lambda: until, sent=sent)])


async def test_a_socket_the_provider_closes_is_opened_again_without_being_asked(
    stand: Stand,
) -> None:
    key, call = stand.call()
    link = _link(stand, key)
    link.open()
    await _all_of(link, "One.")
    assert link._socket is not None
    await asyncio.sleep(1.1)
    await link._socket.close()
    for _ in range(100):
        if call.gnani_sockets == 2:
            break
        await asyncio.sleep(0.02)
    assert call.gnani_sockets == 2
    assert await _all_of(link, "Two.")
    link.close()


async def test_a_refused_socket_is_said_at_once_and_tried_again_behind_it(stand: Stand) -> None:
    key, call = stand.call()
    call.gnani_refuses.append(503)
    link = _link(stand, key)
    link.open()
    began = time.monotonic()
    with pytest.raises(VoiceLostError, match="refused"):
        await _all_of(link, "One.")
    assert time.monotonic() - began < 1
    await asyncio.sleep(0.8)
    assert await _all_of(link, "One.")
    link.close()


async def test_a_refused_key_is_not_tried_again(stand: Stand) -> None:
    key, call = stand.call()
    call.gnani_refuses.append(401)
    link = _link(stand, key)
    for _ in range(2):
        with pytest.raises(VoiceLostError, match="key"):
            await _all_of(link, "One.")
    assert call.gnani_sockets == 1
    link.close()


async def test_a_socket_that_takes_too_long_to_open_is_not_waited_for(stand: Stand) -> None:
    key, call = stand.call()
    call.gnani_open_wait_s = 3.0
    link = _link(stand, key)
    began = time.monotonic()
    with pytest.raises(VoiceLostError, match="slow"):
        await _all_of(link, "One.", within_s=0.3)
    assert time.monotonic() - began < 1
    link.close()


@pytest.mark.parametrize(
    ("heard_s", "left"),
    [
        (0.0, "Come to the shop on Monday morning."),
        (1.0, "the shop on Monday morning."),
        (60.0, "Monday morning."),
    ],
)
def test_a_broken_sentence_is_taken_up_a_word_before_it_broke(heard_s: float, left: str) -> None:
    assert left_to_say("Come to the shop on Monday morning.", heard_s, 14.0) == left


def test_a_number_read_out_digit_by_digit_is_begun_again() -> None:
    line = "Our number is 9 8 7 6 5, 4 3 2 1 0."
    assert left_to_say(line, 2.2, 14.0) == "9 8 7 6 5, 4 3 2 1 0."


@pytest.mark.parametrize("slow", [False, True])
async def test_waiting_for_the_model_is_never_taken_for_a_slow_voice(
    stand: Stand, slow: bool
) -> None:
    """The model is asked twice and its second answer takes longer than a voice is given to make
    its first sound. The thinking line covers it, in the agent's own voice, and the voice's time
    runs only from when the answer is sent to it."""
    line, answer, wait = (
        "There is free parking behind the shop.",
        "Shall I put your name down for a visit?",
        "One moment please.",
    )
    key, call = stand.call(
        line,
        line,
        Reply([answer], wait_s=2.2),
        words=("I will come by car", "okay that is nice to know"),
        voice="gnani",
        speaking={"language": "en-IN"},
        speech={
            "repeats": True,
            "steps": True,
            "wording": True,
            "guesses": True,
            "ask_again_limit_ms": 4000,
            "ask_again_filler_ms": 300,
        },
        manners={"filler_after_ms": 9000, "filler_lines": [wait]},
    )
    phone = await stand.phone(key)
    await phone.until_agent_stops()
    phone.say(0.6)
    await phone.until_agent_stops()
    if slow:
        # The thinking line is spoken at once, and the answer after it never.
        call.gnani_waits.extend([0.0, None])
    phone.say(0.6)
    await phone.until_agent_speaks(8)
    before = len(phone.received)
    await phone.until_agent_stops(quiet_s=3.0)
    report = await over(call, phone)
    assert " ".join(said_by(report, "agent")) == f"{OPENING} {line} {wait} {answer}"
    assert report["fillers"] == [wait]
    heard = who_spoke(bytes(phone.received[before:]))
    if slow:
        assert report["stand_in_why"] == "slow" and heard == ["gnani", "sarvam"]
        assert call.spoken.count(answer) == 1 and wait not in call.spoken
    else:
        assert report["stand_in_why"] == "" and heard == ["gnani"]
        assert call.gnani_sockets == 1


async def test_the_last_line_is_said_by_whoever_still_can(stand: Stand) -> None:
    _, call = stand.call(voice="gnani")
    cfg = worker_settings(stand.doubles)
    session = VoiceSession.model_validate(call.session)
    said = await last_words(cfg, session, TROUBLE)
    assert said is not None and said.stand_in, "the voice the call had already moved to"
    dead = worker_settings(stand.doubles, sarvam_speech_http_url="http://127.0.0.1:9/none")
    own = await last_words(dead, session, TROUBLE)
    assert own is not None and not own.stand_in
    assert who_spoke(own.sound) == ["gnani"]


def test_a_gnani_voice_without_its_key_is_refused_by_name(stand: Stand) -> None:
    _, call = stand.call(voice="gnani", keys={"gnani": None})
    session = VoiceSession.model_validate(call.session)
    from pipecat.processors.aggregators.llm_context import LLMContext
    from voice_worker.ledger import CallLedger

    with pytest.raises(ValueError, match="Gnani key"):
        build_voice(worker_settings(stand.doubles), session, CallLedger(LLMContext()))
