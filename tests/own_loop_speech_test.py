"""What the API tells our own call loop about hearing and answering (D-1118), and what it makes of
the times the loop reports."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from apps.api.agents.call_handling import platform_turn_detection, platform_turn_silence_ms
from apps.api.agents.voice_stamp import stamp_of
from apps.api.core.settings import get_settings
from apps.api.engine.hosted_platform import settings_not_followed, turn_detection_modes
from apps.api.engine.pipecat import PipecatEngine, report_quality, report_timeline
from apps.api.engine.voice_parts import on_the_calls_clock, one_report
from apps.api.engine.voice_records import HeldAgent
from apps.api.engine.voice_sessions import SessionCall, build_session, opening_words
from apps.api.ops.call_words_routes import MAX_LIST_ITEMS
from whyb_shared import call_words, spoken_style
from whyb_shared.engine import AgentConfig, ByokVoiceTuning
from whyb_shared.voice_session import (
    CallReport,
    CallSpend,
    ReportedTurn,
    ServiceTiming,
    TurnTiming,
    VoiceSession,
)


def agent(**over: Any) -> HeldAgent:
    values: dict[str, Any] = {
        "tenant_id": "0192f0c1-0000-7000-8000-000000000001",
        "agent_id": "0192f0c1-0000-7000-8000-000000000002",
        "name": "Varsha",
        "direction": "inbound",
        "language_primary": "te-IN",
        "system_prompt": "Answer the phone.",
        "opening_line": "Hello, this is the shop.",
        "engine_voice_id": "sarvam-v3-priya",
        "turn_detection": "ear",
    }
    return HeldAgent(
        ref="pipecat:t:a",
        config=AgentConfig(**{**values, **over}),
        tools=(),
        override=None,
        forward=None,
        updated_at=datetime.now(UTC),
    )


def session(**over: Any) -> VoiceSession:
    call = SessionCall(ref="pipecat:t:c", direction="inbound", time_limit_s=600, values={})
    return build_session(agent(**over), call)


def test_the_call_settings_our_loop_used_to_ignore_reach_it() -> None:
    manners = session(
        ambience="office-quiet",
        ambience_volume_pct=30,
        reask_after_ms=4000,
        thinking_repeat_ms=1800,
    ).manners
    assert (manners.background_sound, manners.background_volume_pct) == ("office-quiet", 30)
    assert (manners.reask_after_ms, manners.filler_repeat_ms) == (4000, 1800)
    off = session(ambience=None, reask_after_ms=0).manners
    assert off.background_sound is None and off.reask_after_ms is None


@pytest.mark.parametrize(
    ("saved", "sent"),
    [("timer", "timer"), ("ear", "ear"), ("smart", "check"), ("timer_v2", "check")],
)
def test_how_a_turn_ends_in_the_loops_words(saved: str, sent: str) -> None:
    assert session(turn_detection=saved, early_answers=False).turn_taking.mode == sent
    assert session(early_answers=False).turn_taking.early_answers is False


def test_the_waits_and_the_ear_are_the_consoles(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in {
        "own_loop_unfinished_wait_ms": 900,
        "own_loop_number_wait_ms": 3000,
        "own_loop_noise_wait_ms": 1500,
        "own_loop_speech_threshold_percent": 45,
        "own_loop_min_speech_ms": 180,
    }.items():
        monkeypatch.setattr(get_settings(), name, value)
    sent = session()
    waits = sent.turn_taking
    assert (waits.unfinished_wait_ms, waits.number_wait_ms, waits.noise_wait_ms) == (
        900,
        3000,
        1500,
    )
    assert (sent.hearing.threshold, sent.hearing.min_speech_ms) == (0.45, 180)


def test_a_call_listens_for_its_own_languages_and_english() -> None:
    table = call_words.table("turn_taking.listening")
    telugu, hindi = session().turn_taking, session(languages_extra=("hi-IN",)).turn_taking
    assert set(table["te"]) | set(table["en"]) <= set(telugu.listening)
    assert not set(table["hi"]) & set(telugu.listening)
    assert set(table["hi"]) <= set(hindi.listening)
    stalls = call_words.table("turn_checks.stall_words")["te"]
    assert set(stalls["acknowledgements"]) <= set(telugu.listening)
    assert set(stalls["waits"]) <= set(telugu.stop)
    assert "nine" in telugu.digits and telugu.number_question


def test_an_edited_word_list_reaches_the_next_call() -> None:
    edited = {**call_words.shipped()["turn_taking.listening"], "te": ["zzword"]}
    call_words.install({"turn_taking.listening": edited})
    try:
        assert "zzword" in session().turn_taking.listening
    finally:
        call_words.install(None)


def test_as_many_words_as_the_console_saves_still_make_a_call() -> None:
    """Refused by the contract, one word too many was no session for any call."""
    words = [f"word{number}" for number in range(MAX_LIST_ITEMS)]
    edited = {
        name: {**call_words.shipped()[name], "te": words}
        for name in ("turn_taking.listening", "turn_taking.stop", "turn_taking.more_to_come")
    }
    call_words.install({**edited, "turn_taking.english_digits": words})
    try:
        sent = session().turn_taking
    finally:
        call_words.install(None)
    for listed in (sent.listening, sent.stop, sent.more_to_come, sent.digits):
        assert set(words) <= set(listed)


def test_a_studio_voice_reads_figures_the_way_the_founder_has_them_said() -> None:
    studio = {"engine_voice_id": None, "engine_byok_voice_id": "v1"}
    assert session(**studio).speaking.read_numbers_as == "en-IN", (
        "Telugu prices are said in English"
    )
    assert session(**studio, language_primary="hi-IN").speaking.read_numbers_as is None
    assert session().speaking.read_numbers_as is None, "Bulbul has no such setting"
    assert session(languages_extra=("hi-IN",)).speaking.other_languages == ["hi-IN"]


@pytest.mark.parametrize(
    ("main", "extras", "told"),
    [
        ("te-IN", (), "te-IN"),
        ("te-IN", ("en-IN",), "te-IN"),
        ("en-IN", (), "en-IN"),
        ("te-IN", ("hi-IN", "en-IN"), None),
        ("en-IN", ("te-IN",), None),
    ],
)
def test_the_recogniser_is_told_the_language_unless_another_indian_one_is_spoken(
    main: str, extras: tuple[str, ...], told: str | None
) -> None:
    """FAILS IF: an agent of Telugu and English listens for any language, and a short Telugu "yes"
    is heard as Marathi (D-984)."""
    hearing = session(language_primary=main, languages_extra=extras, business="Asha Stores").hearing
    assert (hearing.language, hearing.keyterms) == (told, [])


def test_only_swaps_that_are_right_in_any_sentence_go_with_a_call() -> None:
    sent = session()
    style = spoken_style.style_for("te-IN")
    assert style is not None and sent.speech_swaps is not None
    # A loop built before the marks carries out whatever is in `word_swaps`.
    assert sent.word_swaps == sent.speech_swaps == {"te-IN": list(style.speech_swaps)}
    assert 50 < len(style.speech_swaps) < len(style.word_swaps)


SCRIPT = (
    "[BUSINESS NAMES]\nSay these names of the business exactly like this: "
    'Asha Stores as "Aasha Stores"; Kompally as "Kom pally"\n\n'
    "[SPEAKING STYLE]\nSay these names exactly like this: "
    'Kompally as "Kompalli"\n\n[GOAL]\nSell.\n\n'
    "[OPENING]\nAsha Stores has flats from \u20b945-60 lakhs. Shall I tell you more?"
)


def test_the_names_a_call_is_sent_put_the_agents_own_way_first() -> None:
    sent = session(system_prompt=SCRIPT, business="Asha Stores")
    assert sent.said_names == [
        ("Kompally", "Kompalli"),
        ("Asha Stores", "Aasha Stores"),
        ("Varsha", "Varsha"),
    ]


def test_the_opening_s_figures_and_names_are_made_ready_and_its_notices_are_not_touched() -> None:
    notice = "This is an AI assistant of Asha Stores, shop 24-25."
    recorded = "This call is recorded for 100% quality."
    sent = session(
        system_prompt=SCRIPT,
        business="Asha Stores",
        language_primary="en-IN",
        opening_line=f"{notice} {recorded}",
        ai_notice=notice,
    )
    said = sent.first_words
    held = agent(
        system_prompt=SCRIPT,
        business="Asha Stores",
        language_primary="en-IN",
        opening_line=f"{notice} {recorded}",
        ai_notice=notice,
    )
    assert opening_words(held, {}) == said, "what sound made ahead is keyed on"
    assert opening_words(held, {}, brought="It is \u20b9500.") == "It is five hundred rupees."
    assert notice in said and recorded in said
    assert "Aasha Stores has flats from forty five to sixty lakhs." in said


def test_an_emotion_is_kept_for_english_and_sent_for_no_other_language() -> None:
    studio: dict[str, Any] = {
        "engine_voice_id": None,
        "engine_byok_voice_id": "v1",
        "engine_byok_voice_tuning": ByokVoiceTuning(emotion="calm"),
    }
    assert session(**studio).speaking.emotion is None
    assert session(**studio, language_primary="en-IN").speaking.emotion == "calm"
    assert settings_not_followed("pipecat", "te-IN") == {"emotion"}
    assert settings_not_followed("pipecat", "en-IN") == frozenset()


def test_double_and_triple_reach_the_loop_in_the_agents_languages() -> None:
    turns = session(languages_extra=("hi-IN",)).turn_taking
    for listed, name in ((turns.twice, "twice"), (turns.thrice, "thrice")):
        table = call_words.table(f"turn_taking.{name}")
        assert set(listed) == {word for words in table.values() for word in words}


def test_an_agent_with_none_follows_the_console(monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = get_settings()
    monkeypatch.setattr(cfg, "own_loop_turn_detection", "timer_v2")
    monkeypatch.setattr(cfg, "call_turn_silence_ms", 250)
    assert platform_turn_detection() == "timer_v2"
    assert platform_turn_silence_ms() == 250, "one pause, counted from the last sound"


def test_what_a_screen_may_offer_on_each_engine() -> None:
    assert turn_detection_modes("pipecat") == ("timer", "ear", "timer_v2")
    assert turn_detection_modes("bolna") == ()


def test_a_call_is_stamped_with_what_it_really_ran_on() -> None:
    config = agent(thinking_delay_ms=1700).config
    stamp = stamp_of(config, PipecatEngine())
    assert (stamp["turn_detection"], stamp["filler_delay_ms"]) == ("ear", 1700)


# -- what the loop reports ---------------------------------------------------------------------


def report(*timings: TurnTiming, turns: list[ReportedTurn] | None = None) -> CallReport:
    ended = datetime.now(UTC)
    return CallReport(
        engine_call_id="pipecat:t:c",
        carrier_call_id="c",
        end_reason="caller_hung_up",
        answered_at=ended - timedelta(seconds=60),
        ended_at=ended,
        prompt_sha256="x",
        turns=turns or [],
        timings=list(timings),
    )


STEPS = TurnTiming(
    turn=0,
    caller_stopped_ms=5000,
    heard_ms=900,
    decided_ms=950,
    asked_ms=260,
    first_token_ms=1000,
    first_sentence_ms=1200,
    first_audio_ms=1100,
    answer_audio_ms=1500,
    filler_first=True,
)


def test_every_step_of_a_turn_reaches_the_call_record() -> None:
    timeline = report_timeline(report(STEPS))
    assert timeline is not None
    turn = timeline.turns[0]
    assert turn.turn == 1 and turn.caller_stopped_at_ms == 5000
    assert (turn.recogniser_ms, turn.wait_before_decision_ms, turn.ear_check_ms) == (900, 950, 50)
    assert (turn.model_asked_ms, turn.model_first_sentence_ms, turn.voice_ms) == (260, 740, 300)
    assert (turn.first_sound_ms, turn.first_sound_kind, turn.answer_ms) == (1100, "filler", 1500)


def test_a_slow_answer_behind_a_filler_is_still_a_slow_answer() -> None:
    quality = report_quality(report(STEPS))
    assert quality is not None
    assert quality.answer_ms_median == 1500, "not left out because a filler came first"
    assert quality.reply_ms_median == 1100
    assert quality.first_token_ms_median == 740, "from the model being asked"


def test_a_report_from_an_older_loop_still_reads() -> None:
    old = report(
        TurnTiming(turn=0, first_token_ms=420, first_audio_ms=900),
        TurnTiming(turn=1, first_token_ms=500, first_audio_ms=600, filler_first=True),
    )
    quality, timeline = report_quality(old), report_timeline(old)
    assert quality is not None and timeline is not None
    assert (quality.answer_ms_median, quality.first_token_ms_median) == (900, 500)
    assert [turn.answer_ms for turn in timeline.turns] == [900, None]


def test_dead_air_is_there_for_the_healer_to_see() -> None:
    quality = report_quality(
        report(
            STEPS,
            turns=[
                ReportedTurn(speaker="agent", text="a", start_ms=0, end_ms=2000),
                ReportedTurn(speaker="caller", text="b", start_ms=3000, end_ms=4000),
                ReportedTurn(speaker="agent", text="c", start_ms=16_500, end_ms=18_000),
            ],
        )
    )
    assert quality is not None
    assert (quality.long_silences, quality.longest_silence_s) == (1, 12.5)


def test_a_turn_of_a_later_part_is_on_the_calls_clock() -> None:
    moved = on_the_calls_clock(report(STEPS), 60_000)
    assert moved.timings[0].caller_stopped_ms == 65_000
    assert moved.timings[0].heard_ms == 900


# -- what the providers measured, and a call in parts -------------------------------------------


def _timed(part: str, measure: str, count: int, median: int, p90: int, most: int) -> ServiceTiming:
    return ServiceTiming.model_validate(
        {
            "part": part,
            "measure": measure,
            "count": count,
            "median_ms": median,
            "p90_ms": p90,
            "max_ms": most,
        }
    )


def test_the_providers_own_timings_and_the_keys_pressed_reach_the_quality() -> None:
    told = report(STEPS).model_copy(
        update={
            "service_timings": [
                _timed("thinking", "ttfb", 4, 310, 520, 600),
                _timed("thinking", "processing", 4, 900, 1400, 1500),
                _timed("speaking", "ttfb", 5, 180, 240, 260),
                _timed("hearing", "processing", 6, 70, 110, 130),
            ],
            "keypad_entries": 3,
        }
    )
    quality = report_quality(told)
    assert quality is not None
    assert (quality.thinking_first_byte_ms_median, quality.thinking_first_byte_ms_p90) == (310, 520)
    assert (quality.speaking_first_byte_ms_median, quality.speaking_first_byte_ms_p90) == (180, 240)
    assert (quality.hearing_processing_ms_median, quality.hearing_processing_ms_p90) == (70, 110)
    assert quality.keypad_entries == 3
    unmeasured = report_quality(report(STEPS))
    assert unmeasured is not None and unmeasured.thinking_first_byte_ms_median is None


def test_keys_pressed_on_a_call_with_no_turn_are_still_kept() -> None:
    quality = report_quality(report().model_copy(update={"keypad_entries": 2}))
    assert quality is not None and quality.keypad_entries == 2
    assert report_quality(report()) is None


def _part(ended_s: int, **fields: Any) -> CallReport:
    told = report(STEPS)
    return told.model_copy(
        update={"ended_at": told.answered_at + timedelta(seconds=ended_s), **fields}
    )


def test_a_call_in_parts_adds_its_counts_and_keeps_why_with_what_failed() -> None:
    first = _part(
        30,
        failed_provider="speaking",
        failure_category="quota",
        answered_by="person",
        keypad_entries=2,
        service_spend=CallSpend(input_tokens=100, spoken_characters=40),
        side_spend=CallSpend(input_tokens=300),
        service_timings=[_timed("thinking", "ttfb", 3, 300, 500, 700)],
    )
    second = _part(
        90,
        failed_provider="thinking",
        failure_category="authentication",
        keypad_entries=1,
        service_timings=[
            _timed("thinking", "ttfb", 1, 600, 650, 900),
            _timed("speaking", "ttfb", 2, 200, 250, 260),
        ],
    )
    third = _part(
        120,
        service_spend=CallSpend(input_tokens=50, heard_seconds=4.5),
        side_spend=CallSpend(input_tokens=120, spoken_characters=9),
    )
    whole = one_report([third, first, second])
    assert (whole.failed_provider, whole.failure_category) == ("speaking", "quota")
    assert whole.answered_by == "person"
    assert whole.keypad_entries == 3
    assert whole.service_spend == CallSpend(
        input_tokens=150, spoken_characters=40, heard_seconds=4.5
    )
    assert whole.side_spend == CallSpend(input_tokens=420, spoken_characters=9)
    speaking, thinking = whole.service_timings
    # Count-weighted median; the highest part's p90, which the call's cannot exceed.
    assert (thinking.part, thinking.count, thinking.median_ms) == ("thinking", 4, 375)
    assert (thinking.p90_ms, thinking.max_ms) == (650, 900)
    assert (speaking.part, speaking.count, speaking.median_ms) == ("speaking", 2, 200)


def test_a_call_in_parts_none_of_which_failed_or_counted_says_so() -> None:
    whole = one_report([_part(30), _part(60)])
    assert (whole.failed_provider, whole.failure_category, whole.answered_by) == ("", "", "")
    assert whole.service_spend is None and whole.service_timings == []
    assert whole.side_spend is None
