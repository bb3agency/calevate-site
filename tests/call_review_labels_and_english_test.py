"""The call review on shapes of the Rytu Khata call of 29 Nov 2026 (08:25) it misread.

A Telugu turn naming an English screen label that is itself an action word ("'Select
Language'") was counted as two things to do; a caller asking for English, in Telugu or in
English, had the agent's English reply named "Answered in a different language"; and the
third-person check heard English alone, with no entry for other languages' words. The Telugu
lines are the call's own words or the same shape, quoted only as what the checks must read.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass

import pytest
from apps.api.agents.call_mistakes import mistakes_in
from apps.api.agents.script_lint import stacked_line
from apps.api.agents.turn_checks import asks_for_english, english_run, turn_problems
from calevate_shared import call_words
from tests import call_2026_11_29_0825_test as call


@dataclass(frozen=True)
class _T:
    idx: int
    speaker: str
    text: str


def _call(*lines: tuple[str, str]) -> list[_T]:
    return [_T(i, speaker, text) for i, (speaker, text) in enumerate(lines, 1)]


# --- a quoted screen label is a name, not a second action ------------------------------------


@pytest.mark.parametrize("fragment", ["అందులో 'Select Language' పైన", "'Select Language' అని ఉంటుంది"])
def test_a_telugu_tap_on_a_label_named_select_is_one_action(fragment: str) -> None:
    reply = call._turns()[call._agent_idx(fragment) - 1].text
    assert not stacked_line(reply)
    assert "several_actions" not in {p.kind for p in turn_problems(reply, language="te-IN")}


def test_the_call_names_several_actions_first_where_two_were_given() -> None:
    found = mistakes_in(call._turns(), language="te-IN", context=call.CONTEXT)
    assert found["several_actions"] == call._agent_idx("పొలం పేరు టైప్")


def test_two_actions_around_a_label_are_still_two() -> None:
    # Two Telugu verbs, with labels between them.
    assert stacked_line(call._turns()[call._agent_idx("సేల్స్ కోసం") - 1].text)
    # An English line keeps its labels: the second action is given by the label alone.
    assert stacked_line("Tap 'Open', then 'Install'.")
    assert stacked_line("Don't wait, tap 'Save' and then open the list.")


# --- a caller asking for English --------------------------------------------------------------


@pytest.mark.parametrize(
    "said",
    [
        "Can you speak in English please?",
        "English lo cheppandi.",
        "కొంచెం ఇంగ్లీష్లో చెప్పండి.",
        "నాకు ఇంగ్లీష్ వచ్చు, పర్లేదు.",
        "इंग्लिश में बोलिए।",
    ],
)
def test_a_line_naming_english_asks_for_it(said: str) -> None:
    assert asks_for_english(said)
    assert english_run(0, said, "te-IN") >= 2


@pytest.mark.parametrize(
    "said",
    [
        "I don't know English.",
        "I can't follow English, say it in Telugu.",
        "मुझे इंग्लिश नहीं आती।",
        "Look at the angle of the screen.",
        "ఓకే చేశాను.",
        "",
    ],
)
def test_a_line_refusing_english_or_not_naming_it_asks_for_nothing(said: str) -> None:
    assert not asks_for_english(said)


ENGLISH_REPLY = "Sure. You can note every expense and sale in the app as it happens."


@pytest.mark.parametrize("asked", ["కొంచెం ఇంగ్లీష్లో చెప్పండి.", "Please talk to me in English."])
def test_an_english_reply_to_a_request_for_english_is_no_wrong_language(asked: str) -> None:
    turns = _call(
        ("agent", "నమస్కారం అండి, రైతుఖాతా నుంచి మాట్లాడుతున్నాను."),
        ("caller", "చెప్పండి."),
        ("agent", "మీరు యాప్ వాడుతున్నారా అండి?"),
        ("caller", asked),
        ("agent", ENGLISH_REPLY),
        ("caller", "OK."),
        ("agent", "Shall we add your first expense now?"),
    )
    assert "wrong_language" not in mistakes_in(turns, language="te-IN")


def test_an_english_reply_nobody_asked_for_is_still_wrong_language() -> None:
    turns = _call(
        ("agent", "నమస్కారం అండి, రైతుఖాతా నుంచి మాట్లాడుతున్నాను."),
        ("caller", "చెప్పండి."),
        ("agent", "మీరు యాప్ వాడుతున్నారా అండి?"),
        ("caller", "ఇంకా మొదలుపెట్టలేదు అండి."),
        ("agent", ENGLISH_REPLY),
    )
    assert mistakes_in(turns, language="te-IN")["wrong_language"] == 5


# --- talking about the caller, in the founder's words for other languages ----------------------


@pytest.fixture
def _file_alone() -> Iterator[None]:
    call_words.install(None)
    yield
    call_words.install(None)


def test_third_person_reads_the_founders_words_after_the_english(_file_alone: None) -> None:
    """The script check registry names `turn_checks._THIRD_PERSON` as where the words live,
    so the entry exists and the reply check reads it, English kept in code."""
    assert call_words.shipped()["turn_checks._THIRD_PERSON"] == ""

    def kinds(reply: str) -> set[str]:
        return {p.kind for p in turn_problems(reply, language="te-IN")}

    assert "third_person" in kinds("The caller's number is saved.")
    assert "third_person" not in kinds("zzqcaller number saved.")
    call_words.install({"turn_checks._THIRD_PERSON": "zzqcaller"})
    assert "third_person" in kinds("zzqcaller number saved.")
    assert "third_person" in kinds("The caller's number is saved.")
