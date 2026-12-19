"""What the caller is heard to say and what the voice is sent, on our own loop.

What is proven is the text and the settings that leave us; how a voice says them is for the ear."""

from __future__ import annotations

import json
from collections import deque
from typing import Any

import pytest
from pipecat.processors.aggregators.llm_context import LLMContext
from voice_worker.guard import LeakCheck
from voice_worker.ledger import CallLedger
from voice_worker.letters import ReplyLanguage
from voice_worker.providers import CartesiaVoice, build_voice
from voice_worker.second_answer import Sentences
from voice_worker.turn_taking import CallerWords
from whyb_shared import call_words
from whyb_shared.said_aloud import Wording, said_aloud
from whyb_shared.voice_session import TurnTaking, VoiceSession

from voice_worker_tests.conftest import OPENING, Stand, report_of, said_by, worker_settings
from voice_worker_tests.conftest import session_for as sent_session

TELUGU = "\u0c24\u0c46\u0c32\u0c41\u0c17\u0c41"

# -- swaps ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "right",
    [
        "అవసరం లేదు అండి.",
        "మీకు అవసరం అయితే చెప్పండి.",
        "నేను స్వయంగా వస్తాను.",
        "మీకు స్వాగతం.",
        "కొనుగోలు కోసం call చెయ్యండి.",
    ],
)
def test_a_word_whose_swap_needs_the_sentence_changed_is_left_alone(right: str) -> None:
    assert said_aloud(right, "te-IN") == right


def test_a_swap_that_is_right_anywhere_is_still_made() -> None:
    assert said_aloud("దయచేసి ధర చెప్పగలరా?", "te-IN") == "price చెప్తారా?"


# -- names --------------------------------------------------------------------------------------

NAMES = [("Rytu Khata", "రైతు ఖాతా"), ("సౌందర్య ధర", "సౌందర్య ధర"), ("Plot 24-25", "Plot 24-25")]


@pytest.mark.parametrize(
    ("written", "said"),
    [
        ("Rytu Khata app లో ఉంది.", "రైతు ఖాతా app లో ఉంది."),
        ("rytu-khataలో చూడండి.", "రైతు ఖాతాలో చూడండి."),
        # A business's own name is neither everyday speech nor a figure.
        ("సౌందర్య ధర కి రండి, ధర ₹500.", "సౌందర్య ధర కి రండి, price five hundred rupees."),
        (
            "Plot 24-25 is ready in 24-25 days.",
            "Plot 24-25 is ready in twenty four to twenty five days.",
        ),
        ("Rytu Khatabook is another.", "Rytu Khatabook is another."),
    ],
)
def test_a_taught_name_is_said_as_taught_in_every_reply(written: str, said: str) -> None:
    assert Wording("te-IN", names=NAMES).reply(written) == said


def test_a_line_of_the_business_keeps_its_words_and_has_its_figures_and_names_said() -> None:
    wording = Wording("te-IN", names=NAMES)
    assert wording.line("దయచేసి Rytu Khata కి ₹500.") == "దయచేసి రైతు ఖాతా కి five hundred rupees."


async def test_names_figures_and_the_opening_on_a_whole_call(stand: Stand) -> None:
    opening = "Hello, this is the AI assistant of Asha Stores, shop 24-25."
    key, call = stand.call(
        "Asha Stores sells it for ₹1,25,000.",
        words=("how much is it",),
        first_words=opening,
        said_names=[["Asha Stores", "Aasha Stores"]],
        speaking={"language": "en-IN"},
    )
    phone = await stand.phone(key)
    await phone.until_agent_stops()
    phone.say(0.6)
    await phone.until_agent_speaks(8)
    await phone.until_agent_stops()
    await phone.hang_up()
    report = await report_of(call)
    assert said_by(report, "agent") == [
        opening,
        "Aasha Stores sells it for one lakh twenty five thousand rupees.",
    ]


def test_the_agent_may_say_its_opening_again_though_its_figures_were_written_out() -> None:
    opening = "We have farm land near Kompally from \u20b945-60 lakhs an acre for you today."
    prompt = f"You speak for a business. You open with: {opening} Then wait for them."
    wording = Wording("en-IN", names=[("Kompally", "Kom pally")])
    leak = LeakCheck(prompt, wording.line(opening), [], wording.line)
    assert not leak.recites(opening)
    assert LeakCheck(prompt, wording.line(opening), []).recites(opening), "what this prevents"


# -- the language of a turn ----------------------------------------------------------------------


async def _one_turn(stand: Stand, **call_is: Any) -> tuple[Any, dict[str, Any]]:
    key, call = stand.call(
        "Fine.",
        words=("aata padat nahi",),
        hearing={"language": None, "keyterms": []},
        speaking={"language": "te-IN", "other_languages": ["hi-IN", "en-IN"]},
    )
    for name, value in call_is.items():
        setattr(call, name, value)
    phone = await stand.phone(key)
    await phone.until_agent_stops()
    phone.say(0.6)
    await phone.until_agent_speaks(8)
    await phone.until_agent_stops()
    await phone.hang_up()
    return call, await report_of(call)


async def test_a_turn_heard_in_a_language_the_agent_does_not_speak_is_heard_again(
    stand: Stand,
) -> None:
    call, report = await _one_turn(stand, heard_in=deque(["mr-IN"]), heard_again="avunu undi")
    assert call.hearing_query["language_code"] == "auto"
    assert said_by(report, "caller") == ["avunu undi"]
    (again,) = call.sent_again
    assert (again["model"], again["mode"], again["language_code"], again["rate"]) == (
        "saaras:v4",
        "transcribe",
        "te-IN",
        8000,
    )
    # The whole turn and a breath before it, not the call so far.
    assert 0.6 <= again["seconds"] <= 2.5


@pytest.mark.parametrize("found", ["hi-IN", "te-IN", "en-IN"])
async def test_a_turn_in_a_language_the_agent_speaks_is_kept(stand: Stand, found: str) -> None:
    call, report = await _one_turn(stand, heard_in=deque([found]), heard_again="never")
    assert said_by(report, "caller") == ["aata padat nahi"] and call.sent_again == []


@pytest.mark.parametrize(
    "trouble",
    [{"heard_again_status": 500}, {"heard_again_wait_s": 3.0}, {"heard_again": ""}],
)
async def test_a_turn_that_cannot_be_heard_again_is_taken_as_it_was(
    stand: Stand, trouble: dict[str, Any]
) -> None:
    _, report = await _one_turn(
        stand, **{"heard_again": "avunu", **trouble}, heard_in=deque(["mr-IN"])
    )
    assert said_by(report, "caller") == ["aata padat nahi"]


# -- the language of a reply ------------------------------------------------------------


def test_a_reply_that_begins_in_english_is_still_in_the_call_s_language() -> None:
    english, telugu = "Two BHK flats, seventy lakhs.", f"{TELUGU} {TELUGU}."
    spoken = ReplyLanguage("te-IN", ["en-IN", "hi-IN"])
    assert spoken.begins(english, caller=TELUGU) == "te-IN"
    spoken.goes_on(telugu)
    assert spoken.begins(english, caller=TELUGU) == "te-IN", "the last one went on in Telugu"
    assert spoken.begins(english, caller=TELUGU) == "en-IN", "the last one was English throughout"
    assert spoken.begins(telugu, caller=TELUGU) == "te-IN"
    assert spoken.begins(english, caller="I want it in English") == "en-IN"
    assert ReplyLanguage("en-IN", ["te-IN"]).begins(english, caller="") == "en-IN"


def _studio(language: str, others: list[str]) -> CartesiaVoice:
    session = VoiceSession.model_validate(
        sent_session(
            "k",
            "http://x",
            voice="cartesia",
            speaking={
                "language": language,
                "other_languages": others,
                "emotion": "calm",
                "speed": 1.1,
                "read_numbers_as": "en-IN",
            },
        )
    )
    voice = build_voice(worker_settings("http://x"), session, CallLedger(LLMContext()))
    assert isinstance(voice, CartesiaVoice)
    return voice


def test_an_emotion_goes_with_english_speech_alone_and_figures_with_their_own_language() -> None:
    voice = _studio("te-IN", ["hi-IN", "en-IN"])
    voice._spoken_in = {"t": "te-IN", "h": "hi-IN", "e": "en-IN"}
    telugu, hindi, english = (
        json.loads(voice._build_msg(text="x", context_id=c)) for c in ("t", "h", "e")
    )
    assert "emotion" not in telugu["generation_config"] and telugu["normalization"] == "en-IN"
    assert "emotion" not in hindi["generation_config"] and "normalization" not in hindi
    assert english["generation_config"] == {"speed": 1.1, "emotion": "calm"}
    assert english["normalization"] == "en-IN"


# -- sentences and numbers -----------------------------------------------------------------------


async def test_an_abbreviation_in_the_middle_does_not_end_a_sentence() -> None:
    sentences = Sentences("te-IN")
    got: list[str] = []
    for piece in ("It is 1200 sq", ". ft. in all", ". Shall I book? Yes it is 900 sq."):
        got += await sentences.add(piece)
    got += await sentences.rest()
    assert got == ["It is 1200 sq. ft. in all.", "Shall I book?", "Yes it is 900 sq."]
    assert await sentences.rest() == []


def _digits(name: str) -> list[str]:
    return [w for words in call_words.table(f"turn_taking.{name}").values() for w in words]


@pytest.mark.parametrize(
    ("said", "waits"),
    [
        ("nine eight four double eight", True),
        ("nine eight double", True),
        ("triple nine eight four", True),
        ("nine eight four double eight one two triple three", False),
        ("double bedroom", False),
        ("నైన్ ఎయిట్ ఫోర్ డబుల్ ఎయిట్", True),
    ],
)
def test_a_number_said_with_double_and_triple_is_waited_for(said: str, waits: bool) -> None:
    words = CallerWords(
        TurnTaking(
            digits=[
                *call_words.words("turn_checks._DIGIT_WORDS.1"),
                *call_words.words("turn_taking.english_digits"),
            ],
            twice=_digits("twice"),
            thrice=_digits("thrice"),
            number_question="phone number",
        )
    )
    assert (words.wait_ms(said, "What is your phone number?") == 2500) is waits


async def test_the_shipped_opening_is_said_as_our_api_wrote_it(stand: Stand) -> None:
    key, call = stand.call()
    phone = await stand.phone(key)
    await phone.until_agent_stops()
    await phone.hang_up()
    assert said_by(await report_of(call), "agent") == [OPENING]
