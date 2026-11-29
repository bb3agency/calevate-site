"""The Rytu Khata call of 29 Nov 2026: turn after turn ended "... చేయండి అండి", "నొక్కండి
అండి". A polite request already has అండి joined to it, so the founder's rule is the joined
word alone, in its spoken form: చెయ్యండి, చెప్పండి."""

from __future__ import annotations

import pytest
from apps.api.agents.call_rules import said_line_problem
from apps.api.agents.script_lint import LintContext, later_problem, names_caller_action
from apps.api.agents.turn_checks import turn_problems
from apps.api.compliance.optout import detect_opt_out
from apps.workers.step_writer import undoubled
from calevate_shared.spoken_guard import honorific_once, honorific_said_twice, spoken_swapped
from calevate_shared.spoken_style import style_for

TELUGU = "te-IN"


@pytest.mark.parametrize(
    ("said", "kept"),
    [
        ("ముందుగా మీ ఫోన్ లో Chrome ఓపెన్ చేయండి అండి.", "ముందుగా మీ ఫోన్ లో Chrome ఓపెన్ చేయండి."),
        ("మూడు చుక్కలను నొక్కండి అండి", "మూడు చుక్కలను నొక్కండి"),
        ("స్క్రీన్ కింద చూడండి అండి, అక్కడ ఉంటుంది.", "స్క్రీన్ కింద చూడండి, అక్కడ ఉంటుంది."),
        ("సరేనండి అండి.", "సరేనండి."),
    ],
)
def test_andi_after_a_word_that_already_says_it_is_dropped(said: str, kept: str) -> None:
    assert honorific_said_twice(said) is not None
    assert honorific_once(said) == kept
    assert undoubled(said) == kept


@pytest.mark.parametrize(
    "said",
    [
        "సరే అండి, ఏ ఏరియా?",
        "బండి అండి.",
        "వెండి అండి.",
        "పిండి అండి.",
        "ఇప్పుడు మాట్లాడొచ్చా అండి?",
    ],
)
def test_andi_after_any_other_word_is_left(said: str) -> None:
    assert honorific_said_twice(said) is None
    assert honorific_once(said) == said


def test_a_written_line_saying_it_twice_is_sent_back() -> None:
    problem = said_line_problem("step 2", "ఇప్పుడు 'Save' బటన్ నొక్కండి అండి.")
    assert problem is not None and 'say "నొక్కండి" alone' in problem


def test_a_reply_saying_it_twice_is_flagged_on_the_call() -> None:
    kinds = {p.kind: p.reason for p in turn_problems("Chrome ఓపెన్ చెయ్యండి అండి.", language=TELUGU)}
    assert "the polite ending twice" in kinds["formal_words"]


def test_the_written_form_is_swapped_for_the_spoken_one() -> None:
    assert spoken_swapped("rytukhata.com అని టైప్ చేయండి.", TELUGU) == ("rytukhata.com అని టైప్ చెయ్యండి.")
    kinds = {p.kind for p in turn_problems("టైప్ చేయండి.", language=TELUGU)}
    assert "formal_words" in kinds


def test_the_agents_speaking_rules_say_both() -> None:
    register = style_for(TELUGU).register
    assert "never after ండి: చెయ్యండి, not చేయండి అండి" in register


class _Turn:
    def __init__(self, speaker: str, text: str) -> None:
        self.speaker = speaker
        self.text = text


@pytest.mark.parametrize("said", ["నాకు కాల్ చెయ్యకండి.", "మళ్ళీ ఫోన్ చెయ్యొద్దు."])
def test_a_caller_saying_do_not_call_in_the_spoken_form_is_an_opt_out(said: str) -> None:
    assert detect_opt_out([_Turn("caller", said)]) is not None


def test_the_spoken_form_still_reads_as_an_action_on_the_phone() -> None:
    assert names_caller_action("rytukhata.com అని టైప్ చెయ్యండి.")
    assert names_caller_action("మీ నంబర్ ఎంటర్ చెయ్యండి.")


def test_asking_them_to_call_us_in_the_spoken_form_is_still_caught() -> None:
    context = LintContext(places_calls=True)
    assert later_problem("close", "మాకు కాల్ చెయ్యండి.", context) is not None


def test_a_call_back_hour_said_in_words_breaks_the_owners_rule() -> None:
    from apps.api.agents.script_lint import owner_rule_problem, owner_rules

    rules = owner_rules(["Never promise a call-back time."])
    assert rules
    said = "మంగళవారం ఉదయం పది గంటలకు మీకు కాల్ చేస్తాను."
    assert owner_rule_problem("reply", said, rules) is not None
