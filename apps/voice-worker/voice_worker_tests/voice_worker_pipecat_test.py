"""What the loop takes from Pipecat 1.18: the mailbox check, keys pressed on the phone, the
providers' own measurements, a stand-in voice, and the parts of Pipecat it relies on by name."""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any

import pytest
from loguru import logger
from pipecat.frames.frames import ErrorFrame, Frame, InterruptionFrame
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.frame_processor import FrameDirection
from pipecat.turns.user_stop import ExternalUserTurnStopStrategy
from pipecat.utils.errors import ErrorCategory
from voice_worker import logs
from voice_worker.call import early_stop
from voice_worker.gauges import Gauges
from voice_worker.keypad import PRESSED
from voice_worker.ledger import STAND_IN_VOICE, CallLedger
from voice_worker.lines import stand_in_voice
from voice_worker.manners import Conductor
from voice_worker.providers import CartesiaVoice, build_voice, stand_in_behind
from voice_worker.stages import Ear
from whyb_shared.voice_session import LoopTuning, VoiceSession

from voice_worker_tests.conftest import (
    OPENING,
    Stand,
    report_of,
    said_by,
    session_for,
    worker_settings,
)
from voice_worker_tests.doubles import Reply

LONG = (
    "We open at nine in the morning and close at six in the evening on every day of the week "
    "except the second Sunday of the month. "
)
GREETING = "you have reached the shop please leave a message after the tone"
PLACED: dict[str, Any] = {
    "direction": "outbound",
    "manners": {"leave_on_voicemail": True, "wait_to_open_ms": 400},
}


def a_session(**over: Any) -> VoiceSession:
    return VoiceSession.model_validate(session_for("k", "http://x", **over))


# -- the parts of Pipecat used by name ---------------------------------------------------------


def test_the_early_answer_waits_for_the_second_piece_and_no_longer() -> None:
    """`timeout` reaches `ExternalUserTurnStopStrategy` (PIPECAT-LOOP-FEATURES.md §2.3): were it
    swallowed by `BaseObject`, each turn would wait 0.5 s instead, with no error anywhere."""
    stop = early_stop(LoopTuning())
    assert isinstance(stop, ExternalUserTurnStopStrategy)
    assert stop._timeout == 0.2
    assert stop._speculation_timeout == 5.0
    assert early_stop(LoopTuning(speculation_timeout_ms=2500))._speculation_timeout == 2.5


def test_a_studio_voice_is_kept_inside_the_range_cartesia_takes() -> None:
    def generation(speed: float, volume: float) -> Any:
        session = a_session(voice="cartesia", speaking={"speed": speed, "volume": volume})
        voice = build_voice(worker_settings("http://x"), session, CallLedger(LLMContext()))
        assert isinstance(voice, CartesiaVoice)
        return voice._settings.generation_config

    fast = generation(3.0, 0.1)
    assert (fast.speed, fast.volume) == (1.5, 0.5)
    slow = generation(0.2, 9.0)
    assert (slow.speed, slow.volume) == (0.6, 2.0)
    kept = generation(1.1, 1.3)
    assert (kept.speed, kept.volume) == (1.1, 1.3)


async def test_a_reply_after_a_slow_reopen_is_played_whole(stand: Stand) -> None:
    """Sarvam's socket is reopened after the caller cuts in, and the next reply waits for it.
    Pipecat 1.17 took a wait longer than the voice's quiet limit (3 s) for a reply with no sound,
    and ended it before its sound came (CHANGELOG-v1.18.0.md:480-484)."""
    key, call = stand.call(
        Reply([LONG]), "Yes, on Saturday too.", words=("your hours", "and on Saturday")
    )
    call.speech_reopen_wait_s = 3.6
    phone = await stand.phone(key)
    await phone.until_agent_stops()
    phone.say(0.6)
    await phone.until_agent_speaks()
    await asyncio.sleep(1.5)
    clears = len(phone.clears)
    phone.say(1.0)
    for _ in range(400):
        if len(phone.clears) > clears:
            break
        await asyncio.sleep(0.01)
    await asyncio.sleep(0.5)
    await phone.until_agent_speaks(limit_s=15)
    await phone.until_agent_stops(limit_s=15)
    await phone.hang_up()
    report = await report_of(call)
    assert said_by(report, "agent")[-1] == "Yes, on Saturday too."
    assert call.speech_sockets >= 2, "the socket was reopened"


# -- a person or a mailbox -----------------------------------------------------------------------


async def test_a_mailbox_hears_nothing_and_the_line_closes(stand: Stand) -> None:
    key, call = stand.call(words=(GREETING,), **PLACED)
    call.machine.append("voicemail")
    phone = await stand.phone(key)
    phone.say(2.0)
    await asyncio.wait_for(phone.closed.wait(), 10)
    report = await report_of(call)
    assert (report["end_reason"], report["answered_by"]) == ("voicemail", "machine")
    assert phone.heard_seconds == 0, "not a word of the opening reached the mailbox"
    assert said_by(report, "agent") == []
    asked = call.machine_asked[0]["contents"][0]["parts"][0]["text"]
    assert GREETING in asked
    assert report["spend"]["input_tokens"] >= 300, "the check is counted with the call"


async def test_a_mailbox_hears_nothing_of_an_opening_still_being_made(
    stand: Stand, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A short greeting is judged while the voice is still making the opening, which it goes on
    sending until the verdict's interruption reaches it. Here that takes as long as a loaded
    machine can make it."""
    passed_on = Ear.process_frame

    async def slowly(ear: Ear, frame: Frame, direction: FrameDirection) -> None:
        if isinstance(frame, InterruptionFrame):
            await asyncio.sleep(0.5)
        await passed_on(ear, frame, direction)

    monkeypatch.setattr(Ear, "process_frame", slowly)
    key, call = stand.call(words=("leave a message",), **PLACED)
    call.machine.append("voicemail")
    phone = await stand.phone(key)
    phone.say(0.4)
    await asyncio.wait_for(phone.closed.wait(), 10)
    report = await report_of(call)
    assert report["answered_by"] == "machine"
    assert phone.heard_seconds == 0, "not a word of the opening reached the mailbox"


async def test_a_person_hears_the_whole_opening_once_the_check_is_done(stand: Stand) -> None:
    key, call = stand.call(words=("hello who is this",), **PLACED)
    call.machine.append("conversation")
    phone = await stand.phone(key)
    phone.say(0.8)
    await phone.until_agent_stops(limit_s=10)
    asked_at = time.monotonic()
    await phone.hang_up()
    report = await report_of(call)
    assert call.machine_asked, "the other side was checked"
    assert phone.first_sound_at is not None and phone.first_sound_at < asked_at
    assert said_by(report, "agent")[0].startswith(OPENING), "notices and all"
    assert report["answered_by"] == "person"


async def test_a_person_who_picks_up_and_waits_hears_the_opening(stand: Stand) -> None:
    key, call = stand.call(**PLACED)
    phone = await stand.phone(key)
    await phone.until_agent_speaks(limit_s=5)
    assert phone.first_sound_at is not None
    assert phone.first_sound_at - phone.connected_at < 4
    await phone.until_agent_stops()
    await phone.hang_up()
    report = await report_of(call)
    assert not call.machine_asked, "nothing was said to ask about"
    assert said_by(report, "agent") == [OPENING]
    assert report["answered_by"] == "person"


async def test_a_message_is_left_after_the_tone_when_the_console_says_so(stand: Stand) -> None:
    message = "I called about your order. Please call us back. Goodbye."
    key, call = stand.call(
        message,
        words=(GREETING,),
        direction="outbound",
        manners={
            "leave_on_voicemail": True,
            "wait_to_open_ms": 400,
            "voicemail_message": True,
            "voicemail_message_wait_ms": 500,
        },
    )
    call.machine.append("voicemail")
    phone = await stand.phone(key)
    phone.say(2.0)
    await asyncio.wait_for(phone.closed.wait(), 20)
    report = await report_of(call)
    assert said_by(report, "agent") == [f"{OPENING} {message}"]
    assert (report["end_reason"], report["answered_by"]) == ("voicemail", "machine")
    told = json.dumps(call.asked[-1]["contents"])
    assert "reached a voicemail" in told


async def test_a_silent_person_hears_the_opening_at_the_longest_quiet_allowed(
    stand: Stand,
) -> None:
    """Each "nothing said" starts the detector's quiet over, so they must come further apart
    than the longest quiet the console allows, or the opening is held for good."""
    key, call = stand.call(
        direction="outbound",
        manners={"leave_on_voicemail": True, "wait_to_open_ms": 400, "voicemail_quiet_ms": 5000},
    )
    phone = await stand.phone(key)
    await phone.until_agent_speaks(limit_s=12)
    assert phone.first_sound_at is not None
    assert phone.first_sound_at - phone.connected_at >= 5
    await phone.until_agent_stops()
    await phone.hang_up()
    report = await report_of(call)
    assert said_by(report, "agent") == [OPENING]
    assert report["answered_by"] == "person"


async def test_a_greeting_that_pauses_is_not_spoken_over(stand: Stand) -> None:
    """The verdict comes in the pause; the message waits for the greeting's real end."""
    message = "I called about your order. Goodbye."
    key, call = stand.call(
        message,
        words=("you have reached the shop", "please leave a message after the tone"),
        direction="outbound",
        manners={
            "leave_on_voicemail": True,
            "wait_to_open_ms": 400,
            "voicemail_message": True,
            "voicemail_message_wait_ms": 2000,
        },
    )
    call.machine.append("voicemail")
    phone = await stand.phone(key)
    phone.say(1.0)
    await asyncio.sleep(3.0)
    assert phone.first_sound_at is None
    phone.say(2.0)
    greeting_ends = time.monotonic() + 2.0
    await asyncio.wait_for(phone.closed.wait(), 25)
    report = await report_of(call)
    assert phone.first_sound_at is not None and phone.first_sound_at > greeting_ends
    assert said_by(report, "agent") == [f"{OPENING} {message}"]
    assert (report["end_reason"], report["answered_by"]) == ("voicemail", "machine")


async def test_a_later_part_of_a_placed_call_is_not_checked_again(stand: Stand) -> None:
    """Whoever came back was already talking to the agent: their words are answered, and a
    check that would hold the agent's speech, or hang up on them, is never started."""
    key, call = stand.call("Nobody is free just now. Shall we call you?", **PLACED)
    call.machine.append("voicemail")
    call.session |= {
        "first_words": "",
        "part": 1,
        "came_back": {"note": "Nobody picked up.", "began_ms": 30_000},
    }
    phone = await stand.phone(key)
    await phone.until_agent_speaks(limit_s=5)
    await phone.until_agent_stops()
    await phone.hang_up()
    report = await report_of(call)
    assert not call.machine_asked
    assert said_by(report, "agent") == ["Nobody is free just now. Shall we call you?"]
    assert report["answered_by"] == "" and report["end_reason"] != "voicemail"


async def test_with_the_hold_off_the_model_alone_decides(stand: Stand) -> None:
    key, call = stand.call(
        Reply(calls=[("voicemail_reached", {})]),
        words=(GREETING,),
        direction="outbound",
        manners={
            "leave_on_voicemail": True,
            "wait_to_open_ms": 400,
            "voicemail_hold_opening": False,
        },
    )
    phone = await stand.phone(key)
    await phone.until_agent_stops()
    phone.say(0.8)
    await asyncio.wait_for(phone.closed.wait(), 5)
    report = await report_of(call)
    assert not call.machine_asked
    assert report["end_reason"] == "voicemail"
    assert report["answered_by"] == ""


# -- keys pressed -----------------------------------------------------------------------------


@pytest.mark.parametrize("carrier", ["plivo", "exotel"])
async def test_keys_pressed_are_an_answer_and_never_logged(
    stand: Stand, carrier: str, capsys: pytest.CaptureFixture[str]
) -> None:
    key, call = stand.call("Thank you, I have your number.")
    logs.set_up_logging("DEBUG")
    try:
        phone = await stand.phone(key, carrier=carrier)  # type: ignore[arg-type]
        await phone.until_agent_stops()
        await phone.press("7319#")
        await phone.until_agent_speaks(limit_s=5)
        await phone.until_agent_stops()
        await phone.hang_up()
        report = await report_of(call)
        out = capsys.readouterr().err
    finally:
        logger.remove()
    entry = PRESSED.format(keys="7319#")
    assert said_by(report, "caller") == [entry]
    assert said_by(report, "agent")[-1] == "Thank you, I have your number."
    assert report["keypad_entries"] == 5
    assert entry in json.dumps(call.asked[-1]["contents"])
    assert "7319" not in out


async def test_keys_pressed_before_the_opening_is_heard_do_not_cut_it(stand: Stand) -> None:
    """As with words: the opening and the notices in it are said whole to whoever picked up."""
    key, call = stand.call(
        "Noted.",
        direction="outbound",
        manners={"wait_to_open_ms": 1500, "leave_on_voicemail": False},
    )
    phone = await stand.phone(key)
    await phone.press("1#")
    await phone.until_agent_speaks(limit_s=6)
    await phone.until_agent_stops(limit_s=10)
    await phone.hang_up()
    report = await report_of(call)
    assert said_by(report, "agent")[0] == OPENING
    assert report["interruptions"] == 0


# -- what Pipecat measured ---------------------------------------------------------------------


async def test_the_providers_own_times_and_counts_come_with_the_report(stand: Stand) -> None:
    key, call = stand.call("We are open till six.", words=("when do you close",))
    phone = await stand.phone(key)
    await phone.until_agent_stops()
    phone.say(0.8)
    await phone.until_agent_speaks()
    await phone.until_agent_stops()
    await phone.hang_up()
    report = await report_of(call)
    measured = {(t["part"], t["measure"]) for t in report["service_timings"]}
    assert {("thinking", "ttfb"), ("speaking", "ttfb")} <= measured
    for timing in report["service_timings"]:
        assert timing["count"] >= 1 and timing["median_ms"] <= timing["max_ms"]
    pipecat, ours = report["service_spend"], report["spend"]
    assert pipecat is not None
    assert pipecat["input_tokens"] == ours["input_tokens"] > 0
    assert pipecat["spoken_characters"] > 0


async def test_what_is_asked_outside_pipecat_is_counted_apart_from_its_count(stand: Stand) -> None:
    """The mailbox check and the turn checks are asked of the model directly: in `spend`, which
    the call is costed on, and in `side_spend`, because Pipecat's count never has them."""
    key, call = stand.call(
        words=("hello who is this", "are you open"),
        turn_taking={"mode": "check"},
        **PLACED,
    )
    call.machine.append("conversation")
    phone = await stand.phone(key)
    phone.say(0.8)
    await phone.until_agent_stops(limit_s=10)
    phone.say(0.8)
    await phone.until_agent_speaks(limit_s=10)
    await phone.until_agent_stops(limit_s=10)
    await phone.hang_up()
    report = await report_of(call)
    assert call.machine_asked and call.checked, "both checks were asked"
    ours, side, pipecat = report["spend"], report["side_spend"], report["service_spend"]
    assert side["input_tokens"] == 300 * len(call.machine_asked) + 120 * len(call.checked)
    assert side["output_tokens"] == 20 * len(call.machine_asked) + 2 * len(call.checked)
    assert pipecat is not None and 0 < pipecat["input_tokens"] < ours["input_tokens"]
    for name in ("input_tokens", "cached_input_tokens", "output_tokens", "spoken_characters"):
        assert ours[name] - side[name] == pipecat[name], name


async def test_why_a_provider_failed_is_on_the_report() -> None:
    async def nothing() -> None:
        """Nothing to do."""

    async def no_sound(_text: str) -> bytes | None:
        return None

    class Queue:
        asked_at, asked_twice = 0.0, False

        async def queue_frame(self, _frame: Any) -> None:
            """Said."""

    ledger = CallLedger(LLMContext())
    conductor = Conductor(
        a_session(), ledger, say_over_http=no_sound, hang_up=nothing, leaving=nothing
    )
    conductor.connect(voice=Queue(), model=Queue(), speaker=Queue())
    conductor.provider_failed(
        "thinking", ErrorFrame("no", category=ErrorCategory.QUOTA), usable=False
    )
    await asyncio.sleep(0.05)
    assert (conductor.failed, conductor.failure_category) == ("thinking", "quota")
    assert conductor.end_reason == "provider_failed"


# -- a stand-in voice ----------------------------------------------------------------------------


def test_only_a_studio_voice_has_a_stand_in() -> None:
    cfg, ledger = worker_settings("http://x"), CallLedger(LLMContext())
    studio = a_session(voice="cartesia")
    behind = stand_in_behind(cfg, studio, ledger, build_voice(cfg, studio, ledger))
    assert behind is not None
    stand_in = behind.services[1]
    assert (stand_in._settings.model, stand_in._settings.voice) == stand_in_voice()
    # Named so its usage is told from the agent's own voice's (`gauges`).
    assert stand_in.name == STAND_IN_VOICE and behind.services[0].name != STAND_IN_VOICE
    clear = a_session()
    assert stand_in_behind(cfg, clear, ledger, build_voice(cfg, clear, ledger)) is None
    off = a_session(voice="cartesia", loop={"voice_failover": False})
    assert stand_in_behind(cfg, off, ledger, build_voice(cfg, off, ledger)) is None


async def test_a_studio_voice_that_cannot_speak_is_stood_in_for(stand: Stand) -> None:
    key, call = stand.call("We are open till six.", words=("when do you close",), voice="cartesia")
    call.refuse_studio = True
    phone = await stand.phone(key)
    await phone.until_agent_stops(limit_s=15)
    phone.say(0.8)
    await phone.until_agent_speaks(limit_s=10)
    await phone.until_agent_stops()
    await phone.hang_up()
    report = await report_of(call)
    assert said_by(report, "agent") == [OPENING, "We are open till six."]
    assert call.speech_config["speaker"] == stand_in_voice()[1]
    assert report["end_reason"] == "caller_hung_up"
    # Another provider's characters, at its own price: never in the agent's voice's count.
    assert report["spend"]["stand_in_characters"] >= len("We are open till six.")


async def test_the_stand_ins_characters_are_counted_apart_on_both_sides() -> None:
    from types import SimpleNamespace

    from pipecat.frames.frames import MetricsFrame
    from pipecat.metrics.metrics import TTSUsageMetricsData

    ledger = CallLedger(LLMContext())
    ledger.sent("a", "Namaskaram.", kind="reply", anchor=0, interruptible=True)
    ledger.sent("b", "We are open.", kind="reply", anchor=0, interruptible=True, stand_in=True)
    assert (ledger.spend.spoken_characters, ledger.spend.stand_in_characters) == (11, 12)

    gauges = Gauges({"CartesiaVoice#0": "speaking", STAND_IN_VOICE: "speaking"})
    frame = MetricsFrame(
        data=[
            TTSUsageMetricsData(processor="CartesiaVoice#0", value=11),
            TTSUsageMetricsData(processor=STAND_IN_VOICE, value=12),
        ]
    )
    await gauges.on_push_frame(SimpleNamespace(frame=frame))  # type: ignore[arg-type]
    counted = gauges.spend()
    assert counted is not None
    assert (counted.spoken_characters, counted.stand_in_characters) == (11, 12)
