"""The recorded calls the checks were written from, and the conversations nothing was wrong with,
put through what our call loop runs on each reply (`tests/speech_stops_replay.py`)."""

from __future__ import annotations

from collections import Counter

import pytest
from tests.speech_stops_replay import (
    Call,
    as_written,
    good_calls,
    mistakes,
    recorded_calls,
    replay,
)
from whyb_shared.speech_stops import HANDLING, SpeechRules, has_figure
from whyb_shared.spoken_guard import textbook_words, without_greeting
from whyb_shared.spoken_moves import asks_when_done
from whyb_shared.spoken_style import style_for
from whyb_shared.turn_checks import content_words, is_question, offers_more, only_reaction


def _counted(calls: list[Call]) -> tuple[Counter[str], Counter[str]]:
    """How many of `calls` show each kind, as the model wrote them and as the caller would hear
    them, a reply the loop asks for again being a new one."""
    before, after = Counter[str](), Counter[str]()
    for call in calls:
        before.update(mistakes(call, as_written(call)).keys())
        after.update(mistakes(call, replay(call, speaks_again=True).turns).keys())
    return before, after


def test_the_kinds_code_can_stop_are_gone_from_the_recorded_calls() -> None:
    before, after = _counted(recorded_calls())
    for kind in (
        "asked_again",
        "asked_done_too_soon",
        "brackets",
        "offered_more_too_soon",
        "opened_again",
        "repeated_turn",
        "suggested_answer",
    ):
        assert before[kind] > 0 and after[kind] == 0, kind
    # What is left of this one answers a line the recogniser wrote a question mark on.
    assert (before["same_opening"], after["same_opening"]) == (5, 1)
    # The textbook words left are the writers' to change (the test below).
    assert sum(after.values()) - after["formal_words"] < sum(before.values()) * 0.6


def test_a_textbook_word_still_heard_is_one_no_code_may_swap() -> None:
    """A swap that needs the rest of its sentence changed is left to the writers (D-1143)."""
    before, after = _counted(recorded_calls())
    assert before["formal_words"] > after["formal_words"]
    for call in recorded_calls():
        style = style_for(call.language)
        assert style is not None
        for turn in replay(call).turns:
            if turn.speaker == "agent":
                left = set(textbook_words(turn.text, call.language))
                assert not left & set(style.speech_swaps), turn.text


def test_a_kind_code_cannot_stop_is_put_to_the_model_on_the_turn() -> None:
    """No model answers a replay, so these are still in the transcript: the note is proved."""
    stops = [stop for call in recorded_calls() for stop in replay(call).stops]
    noted = {kind for kind, how in stops if how == "noted"}
    assert {
        "guessed_place",
        "ignored_change",
        "invented_label",
        "moved_on_unconfirmed",
        "picked_for_them",
        "same_closing",
        "several_actions",
        "spelled_out",
        "too_long",
        "unbacked_claim",
    } <= noted
    assert noted <= {kind for kind, handling in HANDLING.items() if "noted" in handling.ways}


def _a_courtesy(unsaid: str, new: set[str]) -> bool:
    return not without_greeting(unsaid) or all(only_reaction(word) for word in new)


@pytest.mark.parametrize("calls", [recorded_calls(), good_calls()], ids=["recorded", "good"])
def test_nothing_the_caller_had_not_heard_is_lost(calls: list[Call]) -> None:
    """Every sentence not said holds only words the call had said or reactions, or it asks what
    has to wait; and never a figure the caller did not hear."""
    for call in calls:
        done = replay(call)
        assert done.silent == 0, f"{call.name}: a reply with nothing in it"
        heard = content_words(" ".join(turn.text for turn in done.turns))
        for said, unsaid, reply in done.unsaid:
            new = content_words(unsaid) - heard
            waits = is_question(unsaid) or offers_more(unsaid) or asks_when_done(unsaid)
            assert waits or _a_courtesy(unsaid, new), (said, unsaid, reply)
            assert not any(has_figure(word) for word in new), (said, unsaid, reply)


def test_a_good_conversation_is_left_alone() -> None:
    calls = good_calls()
    done = [replay(call) for call in calls]
    replies = sum(each.replies for each in done)
    stopped = sum(n for each in done for (_, how), n in each.stops.items() if how == "dropped")
    assert len(calls) == 135 and replies == 193
    # The five are one looping call, "have you written it?" beside its step, and a second
    # "anything else?".
    assert stopped <= 5
    assert sum(len(each.notes) for each in done) <= 9
    # Four of these are the last line the stored transcript holds, a bare "noted".
    assert sum(len(each.asked_again) for each in done) <= 6


def test_off_is_the_loop_as_it_was() -> None:
    off = SpeechRules(repeats=False, steps=False, wording=False, guesses=False)
    for call in (*recorded_calls(), *good_calls()):
        done = replay(call, off)
        assert done.stops == Counter() and not done.notes and not done.asked_again
        assert not done.unsaid
