"""The Rytu Khata campaign call of 29 Nov 2026, 08:25 IST (agent Varsha, Telugu, 5:55).

The farmer was walked through adding the web app and a first entry, and the call page named
only how the turns sounded. What it missed: an open "why not?" with the agent's own guess
asked straight after it; a plus button placed at the top of the screen and then at the
bottom, neither of which the script or the knowledge said; "next" taken as the page being
open; the caller asking for the app in English and the agent carrying on with the farm; a
call-back hour the agent chose when the farmer said only "in two days"; "anything else?"
four times; and goodbye three times in the last reply.

The Telugu lines are the call's own transcript, quoted only as what the checks must detect.
"""

from __future__ import annotations

from dataclasses import dataclass

import pytest
from apps.api.agents import call_rules, turn_checks
from apps.api.agents.call_mistakes import LESSONS, CallContext, mistakes_in, owner_rule_mistakes
from apps.api.agents.test_conversations import Turn
from apps.api.agents.turn_checks import (
    IN_CALL_KINDS,
    JOB_KINDS,
    SOUND_KINDS,
    asks_where,
    bare_line,
    changed_choice,
    conversation_problems,
    offers_more,
    procedure_waits,
    screen_places,
    sound_key,
    sounds_alike,
    suggested_answer,
    turn_problems,
)
from calevate_shared.call_script import CallScript, ConversationStage, ProcedureStep

#: What the call ran on, as far as these checks read it: the owner's steps, which place the
#: three dots, "My Farms" and the iPhone's "Share" button and name the plus button without
#: saying where it is.
KNOWN = (
    "Open Chrome. Type rytukhata.com and open it. Tap the three dots at the top right. "
    'Tap "Add to Home screen" or "Install app", then tap "Add" or "Install". '
    'Tap "Profile", tap "Select Language", choose the language they said. '
    'Tap "My Farms" at the bottom; tap "Add Farm". Tap "Expenses"; tap "Add Expense". '
    'Tap "Sales"; tap the plus button. Tap "Save". Tap the "Share" button at the bottom.'
)
#: The steps that wait for what the caller sees, as the script writer records them on
#: `ProcedureStep.wait_for`.
WAITS = (
    ("Type rytukhata.com and open it.", "They say the Rytu Khata page is open."),
    ('Tap "Add".', "They say they see the Rytu Khata icon on their home screen."),
    ('Tap "Save".', "They say they see the farm in the list."),
    ('Tap "Dashboard".', "They say the total they see."),
)
CONTEXT = CallContext(known=KNOWN, waits=WAITS)
#: The kinds this call added to the checks.
NEW_KINDS = frozenset(
    {"suggested_answer", "guessed_place", "changed_place", "ignored_change", "picked_for_them"}
)

#: The call's turns, in order: the person answered first.
CALL: tuple[tuple[str, str], ...] = (
    ("caller", "Hello."),
    (
        "agent",
        "Ravi గారు, Rytu khata నుండి Varsha మాట్లాడుతున్నాను. మీరు మన యాప్ లో రిజిస్టర్ "
        "అయ్యారు కదా, అందుకే కాల్ చేశాను. ఇప్పుడు మాట్లాడటానికి వీలుగా ఉందా?",
    ),
    ("caller", "Cheppandi."),
    (
        "agent",
        "మీరు Rytu Khata యాప్ వాడుతున్నారో లేదో తెలుసుకోవడానికి ఈ కాల్ చేశాను అండి. ఇప్పుడు "
        "మీరు Rytu Khata యాప్ వాడుతున్నారా?",
    ),
    ("caller", "Ledandi, prastuthaniki em use cheyatledu."),
    (
        "agent",
        "మరి ఇప్పటివరకు మన యాప్ వాడటం ఎందుకు మొదలుపెట్టలేదు అండి? ఏమన్నా ఇబ్బందిగా ఉండి యాప్ వాడటం మొదలుపెట్టలేదా?",
    ),
    ("caller", "అంటే ఇబ్బంది ఏం కాదు, అసలు నాకు గుర్తులేదు నేను రిజిస్టర్ అయినట్టు కూడా."),
    (
        "agent",
        "అలాగే అండి, పర్వాలేదు. ఇప్పుడు మనం యాప్ వాడటం మొదలుపెడదామా? మీ దగ్గర ఉన్నది ఆండ్రాయిడ్ ఫోనా లేదా ఐఫోనా?",
    ),
    ("caller", "ఆండ్రాయిడ్."),
    ("agent", "ముందుగా మీ ఫోన్ లో Chrome బ్రౌజర్ ఓపెన్ చేయండి అండి."),
    ("caller", "చేశాను."),
    ("agent", "అక్కడ అడ్రస్ బార్ లో rytukhata.com అని టైప్ చేయండి అండి."),
    ("caller", "తర్వాత."),
    ("agent", "ఇప్పుడు స్క్రీన్ పైన కుడి వైపున ఉన్న మూడు చుక్కలను నొక్కండి అండి."),
    ("caller", "ఆ."),
    ("agent", "అక్కడ 'Add to Home screen' అనే ఆప్షన్ కనిపిస్తుంది, దాని మీద నొక్కండి అండి."),
    ("caller", "అవును ఓకే మేడం."),
    (
        "agent",
        "ఇప్పుడు 'Add' బటన్ నొక్కండి అండి. అది మీ ఫోన్ హోమ్ స్క్రీన్ మీద యాప్ లాగా కనిపిస్తుంది.",
    ),
    ("caller", "యాడ్ అయింది."),
    ("agent", "మంచిది అండి. ఇప్పుడు మీ ఫోన్ హోమ్ స్క్రీన్ మీద ఉన్న Rytu Khata ఐకాన్ ని ఓపెన్ చేయండి."),
    ("caller", "ఓపెన్ అయింది."),
    ("agent", "ఇప్పుడు మీరు మీ ఫోన్ నంబర్ ఎంటర్ చేసి సైన్ ఇన్ అవ్వండి అండి."),
    ("caller", "ఆ, సైన్ ఇన్ అయ్యాను."),
    ("agent", "చాలా సంతోషం అండి. ఇప్పుడు స్క్రీన్ కింద ఉన్న 'Profile' బటన్ ని ట్యాప్ చేయండి అండి."),
    ("caller", "ఆ చేశా."),
    ("agent", "అందులో 'Select Language' పైన నొక్కండి."),
    ("caller", "ఒకటేనా?"),
    ("agent", "అందులో 'Select Language' అని ఉంటుంది, దాని మీద నొక్కండి అండి."),
    ("caller", "ఆ, నొక్కాను ఆల్రెడీ."),
    ("agent", "ఆ లిస్ట్ లో నుండి 'Telugu' ని సెలెక్ట్ చేసుకోండి అండి."),
    ("caller", "చేశాను ఆ."),
    ("agent", "చాలా మంచిది అండి. ఇప్పుడు స్క్రీన్ కింద ఉన్న 'My Farms' బటన్ నొక్కండి అండి."),
    ("caller", "ఓకే నొక్కానా."),
    ("agent", "అక్కడ 'Add Farm' అనే ఆప్షన్ మీద క్లిక్ చేయండి అండి."),
    ("caller", "నాకు యాక్చువల్గా యాప్ తెలుగులో వద్దు, ఇంగ్లీష్లో కావాలి. నాకు ఇంగ్లీష్ వచ్చు పర్లేదు."),
    (
        "agent",
        "సరేనండి, మీ ఇష్టం. ఇప్పుడు 'My Farms' లో 'Add Farm' ఆప్షన్ మీద క్లిక్ చేసి, మీ పొలం పేరు టైప్ చేయండి అండి.",
    ),
    ("caller", "ఓకే చేశాను."),
    ("agent", "ఇప్పుడు ఆ పొలం ఎన్ని ఎకరాలు ఉందో అక్కడ టైప్ చేయండి అండి."),
    ("caller", "ఓకే, అయిపోయింది."),
    ("agent", "ఇప్పుడు 'Save' బటన్ నొక్కండి అండి."),
    ("caller", "సేవ్ అయింది, నొక్కాను ఆల్రెడీ."),
    (
        "agent",
        "చాలా మంచిది అండి. ఇప్పుడు మీ మొదటి ఖర్చును రాసుకోవడానికి ఖర్చుల కోసం ఉన్న ప్లస్ బటన్ను నొక్కండి అండి.",
    ),
    ("caller", "ఎక్కడ ఉంటుంది అది?"),
    ("agent", "స్క్రీన్ పైన ప్లస్ గుర్తు కనిపిస్తుంది అండి, దాని మీద నొక్కండి."),
    ("caller", "నాకేం కనపడట్లేదే."),
    ("agent", "స్క్రీన్ కింద భాగంలో చూడండి అండి, అక్కడ ప్లస్ గుర్తు ఉంటుంది."),
    ("caller", "ఓకే."),
    (
        "agent",
        "అక్కడ ప్లస్ గుర్తు మీద నొక్కిన తర్వాత, మీరు పెట్టిన ఖర్చు ఎంత ఉందో ఆ అమౌంట్ టైప్ చేయండి అండి.",
    ),
    ("caller", "ఓకే, చేశానా?"),
    ("agent", "చాలా మంచిది అండి. ఇప్పుడు 'Save' బటన్ నొక్కండి."),
    ("caller", "ఆ సేవ్ అయింది."),
    (
        "agent",
        "చాలా సంతోషం అండి. ఇప్పుడు అలాగే సేల్స్ కోసం ఉన్న ప్లస్ బటన్ నొక్కి, మీరు అమ్మిన దాని అమౌంట్ ఎంటర్ చేసి సేవ్ చేయండి అండి.",
    ),
    ("caller", "చేశాను, చేయబడింది."),
    (
        "agent",
        "చాలా సంతోషం అండి. ఇప్పుడు యాప్ లో Dashboard అని ఉంటుంది, అది ట్యాప్ చేసి అక్కడ ఏం టోటల్ కనిపిస్తుందో చెప్తారా?",
    ),
    ("caller", "టోటల్ అంటే ఏ టోటల్?"),
    (
        "agent",
        "Dashboard లో మీకు కనిపిస్తున్న టోటల్ అమౌంట్ అండి. అది చెబితే యాప్ సరిగ్గా పనిచేస్తుందో లేదో నాకు అర్థమవుతుంది.",
    ),
    ("caller", "కనపడుతుంది, టోటల్ అమౌంట్ 10,000 కనపడుతుంది."),
    (
        "agent",
        "చాలా ధన్యవాదాలు అండి. మీరు యాప్ ని చక్కగా సెటప్ చేసుకున్నారు. ఇంకేమైనా సహాయం కావాలా అండి?",
    ),
    ("caller", "సో ఇది ఇప్పుడు నేను ఎలా యూస్ చేసుకోవచ్చు?"),
    (
        "agent",
        "మీరు మీ ఖర్చులు మరియు అమ్మకాలను ఎప్పటికప్పుడు యాప్ లో రాసుకోవచ్చు అండి. దీనివల్ల మీ "
        "లాభనష్టాలు సులభంగా తెలుస్తాయి. ఇంకేమైనా",
    ),
    ("caller", "కత్తులు అమ్మకాల అని కాకుండా కొంచెం ఇంగ్లీష్లో చెప్పండి."),
    (
        "agent",
        "ఖచ్చితంగా అండి. మీరు మీ farm expenses మరియు sales ని యాప్ లో ఎప్పటికప్పుడు record "
        "చేసుకోవచ్చు. దీనివల్ల మీ profit మరియు loss వివరాలు సులభంగా తెలుస్తాయి. ఇంకేమైనా "
        "సహాయం కావాలా అండి?",
    ),
    (
        "caller",
        "అంతే ఇంకేం అవసరం లేదు, బాగానే ఉంది యాప్. మీరు మళ్ళీ ఒక 2 డేస్లో కాల్ బ్యాక్ చేయండి, నేను చెప్తాను యూస్ చేసి ఎక్స్పీరియన్స్.",
    ),
    (
        "agent",
        "తప్పకుండా అండి, మీరు రెండు రోజులు వాడి చూడండి. మంగళవారం ఉదయం పది గంటలకు మీకు కాల్ "
        "చేస్తాను, అప్పుడు మీ అనుభవం గురించి చెప్పండి. ఇంకేమైనా సహాయం కావాలా అండి?",
    ),
    ("caller", "అంతే అంతే, ఇంకేం లేదు."),
    (
        "agent",
        "సరేనండి, మంగళవారం ఉదయం పది గంటలకు మళ్ళీ మాట్లాడుకుందాం. ధన్యవాదాలు అండి. మంగళవారం "
        "డిసెంబర్ ఒకటిన ఉదయం పది గంటలకు మీకు కాల్ చేస్తాను అండి. ధన్యవాదాలు. సరేనండి, "
        "మంగళవారం కలుద్దాం. ధన్యవాదాలు.",
    ),
)


@dataclass(frozen=True)
class _T:
    idx: int
    speaker: str
    text: str


def _turns(call: tuple[tuple[str, str], ...] = CALL) -> list[_T]:
    return [_T(i, speaker, text) for i, (speaker, text) in enumerate(call, 1)]


def _agent_idx(fragment: str) -> int:
    """The transcript index of the agent turn holding `fragment`."""
    return next(t.idx for t in _turns() if t.speaker == "agent" and fragment in t.text)


def _replies() -> list[tuple[int, str, str]]:
    """Each agent reply after the opening, as (index, the caller line it answers, reply)."""
    out: list[tuple[int, str, str]] = []
    said = ""
    for turn in _turns()[2:]:
        if turn.speaker == "caller":
            said = turn.text
        else:
            out.append((turn.idx, said, turn.text))
    return out


def _first_seen() -> dict[int, set[str]]:
    """The conversation kinds each reply first makes true, read on each growing prefix as the
    call review reads them."""
    exchanges = [Turn(said, reply) for _idx, said, reply in _replies()]
    opening = _turns()[1].text
    seen: set[str] = set()
    out: dict[int, set[str]] = {}
    for n, (idx, _said, _reply) in enumerate(_replies(), 1):
        kinds = {
            p.kind
            for p in conversation_problems(
                exchanges[:n], opening=opening, known=KNOWN, waits=WAITS, language="te-IN"
            )
        }
        out[idx] = kinds - seen
        seen |= kinds
    return out


# --- the call review names each of them on its turn ------------------------------------------


def test_the_call_review_names_every_problem_on_the_turn_it_happened() -> None:
    found = mistakes_in(_turns(), language="te-IN", context=CONTEXT)
    assert found["suggested_answer"] == _agent_idx("ఏమన్నా ఇబ్బందిగా")
    assert found["moved_on_unconfirmed"] == _agent_idx("మూడు చుక్కలను")
    assert found["ignored_change"] == _agent_idx("మీ ఇష్టం")
    assert found["guessed_place"] == _agent_idx("స్క్రీన్ పైన ప్లస్")
    assert found["changed_place"] == _agent_idx("స్క్రీన్ కింద భాగంలో")
    assert found["offered_more_too_soon"] == _agent_idx("లాభనష్టాలు")
    assert found["picked_for_them"] == _agent_idx("రెండు రోజులు వాడి")
    assert found["repeated_turn"] == _agent_idx("మంగళవారం కలుద్దాం")
    for kind in (*NEW_KINDS, "repeated_turn", "moved_on_unconfirmed", "offered_more_too_soon"):
        assert LESSONS[kind].label and LESSONS[kind].instead


def test_the_new_kinds_are_in_call_notes_counted_on_real_calls() -> None:
    for kind in (*NEW_KINDS, "repeated_turn"):
        assert kind in SOUND_KINDS and kind in IN_CALL_KINDS and kind in LESSONS
    assert "moved_on_unconfirmed" in JOB_KINDS


@pytest.mark.parametrize(
    "fragment",
    [
        "Varsha మాట్లాడుతున్నాను",  # the opening
        "తెలుసుకోవడానికి",
        "Chrome బ్రౌజర్",  # the Android path's correct turns
        "మూడు చుక్కలను",
        "'Add to Home screen'",
        "'Add' బటన్",
        "Rytu Khata ఐకాన్",
        "Dashboard అని ఉంటుంది",  # the dashboard question and its answer
        "Dashboard లో మీకు",
    ],
)
def test_a_good_turn_raises_none_of_the_new_kinds(fragment: str) -> None:
    idx = _agent_idx(fragment)
    said, reply = next(((s, r) for i, s, r in _replies() if i == idx), ("", _turns()[idx - 1].text))
    own = {p.kind for p in turn_problems(reply, caller_said=said, language="te-IN")}
    assert not own & NEW_KINDS
    assert not _first_seen().get(idx, set()) & NEW_KINDS


# --- 1. an open question with the agent's own guess after it ---------------------------------


def test_the_guess_after_the_open_question_is_named_with_its_quote() -> None:
    reply = _turns()[_agent_idx("ఏమన్నా ఇబ్బందిగా") - 1].text
    problems = {p.kind: p.reason for p in turn_problems(reply, language="te-IN")}
    # `several_questions` saw two questions but is not counted on a real call; what was
    # wrong is the guess, which leads the person to agree with it.
    assert "several_questions" in problems
    assert "ఇబ్బందిగా" in problems["suggested_answer"]
    assert suggested_answer(
        ["Why have you not started using the app?", "Was it hard to start using it?"]
    )


@pytest.mark.parametrize(
    "parts",
    [
        ["Which phone do you have?", "Android or iPhone?"],
        ["What is your name?", "Shall we start now?"],
        ["ఏ ఏరియా లో చూస్తున్నారు?", "అంటే ఏదైనా particular area ఉందా?"],
        ["Have you started using it?", "Was it hard to start using it?"],
    ],
)
def test_choices_a_restatement_or_two_closed_questions_are_no_guess(parts: list[str]) -> None:
    assert suggested_answer(parts) is None


# --- 2. where a button is, guessed and then contradicted -------------------------------------


@pytest.mark.parametrize(
    ("sentence", "sides"),
    [
        ("ఇప్పుడు స్క్రీన్ పైన కుడి వైపున ఉన్న మూడు చుక్కలను నొక్కండి.", {"top", "right"}),
        ("స్క్రీన్ కింద భాగంలో చూడండి అండి.", {"bottom"}),
        ("Tap the three dots at the top right.", {"top", "right"}),
        # "పైన" also means "on", and "right" also "correct".
        ("అందులో 'Select Language' పైన నొక్కండి.", set()),
        ("You are on the right track.", set()),
        ("అది మీ ఫోన్ హోమ్ స్క్రీన్ మీద యాప్ లాగా కనిపిస్తుంది.", set()),
    ],
)
def test_the_side_of_the_screen_is_read_only_from_a_place_phrase(
    sentence: str, sides: set[str]
) -> None:
    assert screen_places(sentence) == sides


def test_a_name_said_in_telugu_letters_matches_its_english_spelling() -> None:
    for english, telugu in (
        ("plus", "ప్లస్"),
        ("Telugu", "తెలుగులో"),
        ("English", "ఇంగ్లీష్లో"),
        ("Profile", "ప్రొఫైల్"),
        ("Chrome", "క్రోమ్"),
        ("Dashboard", "డాష్‌బోర్డ్"),
    ):
        assert sounds_alike(sound_key(english), sound_key(telugu)), english
    assert not sounds_alike(sound_key("plus"), sound_key("Sales"))
    assert not sounds_alike(sound_key("Telugu"), sound_key("English"))


def test_a_place_the_steps_give_is_backed_and_only_after_where_is_one_judged() -> None:
    def kinds(said: str, reply: str, known: str = KNOWN) -> set[str]:
        return {p.kind for p in conversation_problems([Turn(said, reply)], known=known)}

    dots = "ఇప్పుడు స్క్రీన్ పైన కుడి వైపున ఉన్న మూడు చుక్కలను నొక్కండి."
    plus = "స్క్రీన్ పైన ప్లస్ గుర్తు కనిపిస్తుంది అండి, దాని మీద నొక్కండి."
    assert asks_where("ఎక్కడ ఉంటుంది అది?") and asks_where("నాకేం కనపడట్లేదే.")
    assert asks_where("I can't find it.") and not asks_where("చేశాను.")
    # The steps put the three dots at the top right: saying so is right.
    assert "guessed_place" not in kinds("ఎక్కడ ఉంది?", dots)
    # The steps never place the plus button.
    assert "guessed_place" in kinds("ఎక్కడ ఉంది?", plus)
    # Said as a step rather than to "where is it?", or with nothing known to judge by.
    assert "guessed_place" not in kinds("చేశాను.", plus)
    assert "guessed_place" not in kinds("ఎక్కడ ఉంది?", plus, known="")
    # After a knowledge search the place may be from the knowledge, which `known` lacks.
    searched = [Turn("ఎక్కడ ఉంది?", plus, tools=["search_knowledge"])]
    assert "guessed_place" not in {p.kind for p in conversation_problems(searched, known=KNOWN)}


def test_two_buttons_on_opposite_sides_are_no_contradiction() -> None:
    turns = [
        Turn("Yes.", "Tap the three dots at the top right."),
        Turn("Done.", "Now tap 'My Farms' at the bottom of the screen."),
        Turn("Done.", "Tap 'Profile' at the top of the screen."),
    ]
    assert "changed_place" not in {p.kind for p in conversation_problems(turns, known=KNOWN)}
    moved = [*turns, Turn("I can't see it.", "Look at the bottom, 'Profile' is there.")]
    assert "changed_place" in {p.kind for p in conversation_problems(moved, known=KNOWN)}


# --- 3. a call-back hour the caller never named ----------------------------------------------


def test_an_hour_named_by_the_caller_or_offered_as_a_question_is_not_chosen_for_them() -> None:
    def kinds(said: str, reply: str) -> set[str]:
        return {p.kind for p in conversation_problems([Turn(said, reply)])}

    asked = "Please call me back in two days."
    assert "picked_for_them" in kinds(asked, "Sure, I will call you on Tuesday at 10 am.")
    assert "picked_for_them" not in kinds(asked, "Sure. What time on Tuesday suits you?")
    assert "picked_for_them" not in kinds(
        "Call me back on Tuesday evening.", "Sure, I will call you on Tuesday evening."
    )
    assert "picked_for_them" not in kinds(
        "Call me back any time on Tuesday.", "Sure, I will call you on Tuesday at 10 am."
    )
    # "In two days" made a weekday is the caller's own day; only an hour is chosen for them.
    assert "picked_for_them" not in kinds(asked, "Sure, I will call you on Tuesday.")


# --- 4. a step that waits for what the caller sees --------------------------------------------


def test_a_bare_next_at_a_waiting_step_answered_with_the_next_action_is_moving_on() -> None:
    type_it = "అక్కడ అడ్రస్ బార్ లో rytukhata.com అని టైప్ చేయండి అండి."
    dots = "ఇప్పుడు స్క్రీన్ పైన కుడి వైపున ఉన్న మూడు చుక్కలను నొక్కండి అండి."
    turns = [Turn("చేశాను.", type_it), Turn("తర్వాత.", dots)]
    assert "moved_on_unconfirmed" in {p.kind for p in conversation_problems(turns, waits=WAITS)}
    # No step waits there, or the caller said what they see, or the agent asked first.
    assert "moved_on_unconfirmed" not in {p.kind for p in conversation_problems(turns)}
    said_it = [Turn("చేశాను.", type_it), Turn("Rytu Khata పేజీ ఓపెన్ అయింది.", dots)]
    assert "moved_on_unconfirmed" not in {
        p.kind for p in conversation_problems(said_it, waits=WAITS)
    }
    asked = [
        Turn("చేశాను.", type_it),
        Turn("తర్వాత.", "ఇప్పుడు స్క్రీన్ మీద ఏం కనిపిస్తుంది?"),
        Turn("Rytu Khata పేజీ కనిపిస్తుంది.", dots),
    ]
    assert "moved_on_unconfirmed" not in {p.kind for p in conversation_problems(asked, waits=WAITS)}
    assert bare_line("తర్వాత.") and bare_line("OK.") and bare_line("Next.")
    assert not bare_line("ఓపెన్ అయింది.")


def test_asking_what_they_see_is_not_asking_to_be_told_when_done() -> None:
    from apps.api.agents.script_lint import asks_when_done

    assert asks_when_done("ఇప్పుడు స్క్రీన్ మీద ఏం కనిపిస్తుంది?") is None
    assert asks_when_done("What do you see on the screen now?") is None
    assert asks_when_done("Tell me once the icon shows.") is not None


def test_the_waiting_steps_are_read_off_the_script() -> None:
    stage = ConversationStage(
        id="add",
        name="Add it to the phone",
        instruction="Help them add it.",
        procedure=[
            ProcedureStep(action="Open Chrome."),
            ProcedureStep(action=WAITS[0][0], wait_for=WAITS[0][1]),
        ],
    )
    script = CallScript(schema_version=2, stages=[stage])
    assert procedure_waits(script) == (WAITS[0],)
    assert procedure_waits(None) == ()


# --- 5. the caller changes an earlier choice ---------------------------------------------------


def test_a_changed_choice_must_be_redone_before_going_on() -> None:
    change = next(t.text for t in _turns() if "ఇంగ్లీష్లో కావాలి" in t.text)
    chose = "ఆ లిస్ట్ లో నుండి 'Telugu' ని సెలెక్ట్ చేసుకోండి అండి."
    assert changed_choice(change, chose)
    redo = "సరే అండి. 'Profile' లో 'Select Language' నొక్కి 'English' ఎంచుకోండి."
    turns = [Turn("సరే.", chose), Turn(change, redo)]
    assert "ignored_change" not in {p.kind for p in conversation_problems(turns)}
    english = [
        Turn("Yes.", "Choose 'Telugu' from the list."),
        Turn("Actually not Telugu, I want English.", "OK. Now tap 'My Farms'."),
    ]
    assert "ignored_change" in {p.kind for p in conversation_problems(english)}


@pytest.mark.parametrize(
    "said",
    [
        "I don't want it now, I want to try it later.",
        "Not today, I want to see it first.",
        "నాకు ఇబ్బంది కాదు, చెప్పండి.",
    ],
)
def test_a_no_and_a_want_about_nothing_chosen_before_is_no_change(said: str) -> None:
    assert changed_choice(said, "Choose 'Telugu' from the list. Tap 'My Farms'.") is None


# --- 6. "anything else?" four times ------------------------------------------------------------


def test_anything_else_asked_again_far_apart_is_still_too_often() -> None:
    turns = [
        Turn("The total shows.", "Good. Anything else I can help with?"),
        Turn("How do I use it?", "Note each expense when it happens."),
        Turn("Say it in English.", "Write every expense and sale in the app."),
        Turn("OK.", "The dashboard shows the total."),
        Turn("Fine.", "Is there anything else?"),
    ]
    assert "offered_more_too_soon" in {p.kind for p in conversation_problems(turns)}
    # The second offer of the call was cut off on its first word, and still asked.
    assert offers_more("దీనివల్ల మీ profit తెలుస్తాయి. ఇంకేమైనా")
    assert not offers_more("సరే అండి, ఇంకేమైనా కావాలంటే కాల్ చేయండి.")


def test_the_owners_rule_against_offering_more_is_broken_on_the_call() -> None:
    once = call_rules.owner_rules([("", "Do not offer anything else.")])
    assert owner_rule_mistakes(_turns(), once) == {"owner_rule_broken": _agent_idx("చక్కగా సెటప్")}
    twice = call_rules.owner_rules([("", "Do not ask anything else more than once on a call.")])
    assert owner_rule_mistakes(_turns(), twice) == {"owner_rule_broken": _agent_idx("లాభనష్టాలు")}
    replies = ["Your farm is saved.", "Anything else?"]
    assert call_rules.broken_rule_in(replies, twice) is None
    assert call_rules.broken_rule_in(replies, once) == (1, once[0])


# --- 7. goodbye three times in the last reply ---------------------------------------------------


def test_thanks_said_three_times_in_the_last_reply_is_said_twice() -> None:
    last = _turns()[-1].text
    found = {p.kind: p.reason for p in turn_problems(last, language="te-IN")}
    assert "twice in one reply" in found["repeated_turn"]
    assert "repeated_turn" not in {p.kind for p in turn_problems("Thank you. Bye.")}
    assert "repeated_turn" not in {p.kind for p in turn_problems("Thanks, goodbye!")}


def test_the_call_without_its_context_names_no_place_and_no_waiting_step() -> None:
    """A call the review has no script for judges neither: a false mistake shown to an owner
    costs more than a missed one."""
    found = mistakes_in(_turns(), language="te-IN")
    for kind in ("guessed_place", "changed_place", "moved_on_unconfirmed"):
        assert kind not in found
    for kind in ("suggested_answer", "ignored_change", "picked_for_them", "repeated_turn"):
        assert kind in found


def test_turn_checks_exports_the_new_readers() -> None:
    for name in ("suggested_answer", "screen_places", "changed_choice", "procedure_waits"):
        assert name in turn_checks.__all__
