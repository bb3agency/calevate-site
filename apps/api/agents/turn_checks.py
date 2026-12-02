"""What is wrong with one agent reply as SPEECH, decided by rules rather than a model.

On ThinnestAI nothing stands between the language model and the voice, so every character
of a reply is spoken, and Cartesia reads punctuation and symbols literally (D-739). A
production call of 11 Oct 2026 showed what these rules catch: one turn asked the same
question three times, spoke the caller's line ("whole chilli 1 kg please.") and read out
"[It is 11:03 am now.]" and "(Waiting for your reply.)". The founder's rules (11 Oct 2026):
one or two short sentences, one point or one question, longer only when the caller asked
for detail; everyday spoken words, never the textbook ones `spoken_style.json` lists;
punctuation written for a voice, with no brackets, dashes, slashes, ellipses or bullets;
prices and quantities in words, never "₹120" or "1 kg"; "?" on every question.

Used by the test loop's hard checks (`agents/test_conversations.hard_check`), which fail a
test on a `JOB_KINDS` problem and note the `SOUND_KINDS` ones, and by the in-call model
comparison
(`scripts/compare_in_call_models`).

CONSERVATIVE WHERE A RULE NEEDS JUDGEMENT. A false failure tells an owner their agent is
broken when it is not. The symbol rules are exact (a spoken reply never needs a bracket); the
others fire only on a clear shape: a time only inside a "current time" phrase, never a
business hour; the caller's part only as a speaker label, an order line ending in "please" or
its Telugu or Hindi equivalent, or the agent answering its own either-or question; a sentence
counts towards the length rule only at three words or more; a question without "?" only when
it opens with a question word or ends with a yes/no ending.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from itertools import pairwise
from typing import Final, Literal, Protocol

from calevate_shared.call_script import CallScript
from calevate_shared.call_words import Live as _Live
from calevate_shared.call_words import LivePattern as _LivePattern
from calevate_shared.call_words import extend as _extend
from calevate_shared.call_words import say as _say
from calevate_shared.call_words import table
from calevate_shared.call_words import words as _word_list
from calevate_shared.languages import built_languages, conversational_languages, find_language
from calevate_shared.spoken_guard import (
    has_indic_letters,
    honorific_count,
    honorific_said_twice,
    latin_words,
    markdown_in,
    opens_with_greeting,
    textbook_note,
    textbook_words,
)
from calevate_shared.spoken_marks import BRACKETED
from calevate_shared.spoken_style import style_for

from apps.api.agents.script_lint import (
    CapabilityManifest,
    asks_when_done,
    line_ending,
    line_opener,
    names_caller_action,
    offers_call_back,
    screen_labels,
    stacked_line,
    tells_caller_to_act,
    unbacked_promise,
    unbacked_thing,
)

Kind = Literal[
    "brackets",
    "symbols",
    "time",
    "money_digits",
    "formal_words",
    "speaker_labels",
    "caller_line",
    "repeated_question",
    "several_questions",
    "unmarked_question",
    "too_long",
    "wrong_language",
    "third_person",
    # The specimen call of 11 Oct 2026 (D-749): one reply's own problems,
    "foreign_script",
    "spoken_number",
    # and those only the conversation shows (`conversation_problems`).
    "unconfirmed_action",
    "asked_known_number",
    "partial_number",
    "goodbye_while_asking",
    "repeated_turn",
    # The calls of 21 Oct 2026 (D-849): "I told you the price" about a price never said.
    "false_recall",
    # The calls of 20-22 Oct 2026 (D-856): "do you want to know the price?" instead of it.
    "asks_to_tell",
    # The founder's comparison of 23 Oct 2026 (D-861): a long stretch with no breath mark.
    "no_breath",
    # 20 Nov 2026: a comma in the first sentence, so the voice speaks the words before it on
    # their own (ThinnestAI starts speaking at the first comma once three words exist).
    "early_comma",
    # The Sri Estates call of 23 Oct 2026 (D-864): a second greeting, or "can you talk now?"
    # again, in the first reply after the opening; a salutation mid-reply later on (D-910).
    "opened_again",
    # D-888: "you enquired on our website", which neither the caller nor the facts said.
    "invented_source",
    # D-894: the same short reaction ("మంచిది అండి", "సరే అండి") before reply after reply.
    "same_opening",
    # 24 Nov 2026: the same words ending reply after reply ("... tell me").
    "same_closing",
    # D-910: an unanswered question asked again word for word after the caller's "సరే".
    "asked_again",
    # The Sri Estates call of 28 Oct 2026 (D-912): "two BHK or three BHK?", an unclear
    # answer taken as one of them, and "I'll speak slowly from now on".
    "offered_numbers",
    "picked_for_them",
    "promised_pace",
    # D-945 (the call of 30 Oct 2026): "who is this?" answered and a question stacked on it.
    "stacked_after_who",
    # D-945: a name the caller already gave asked for again.
    "reasked_name",
    # D-945: a promise of what the account cannot do (`agents/script_lint.unbacked_promise`).
    "unbacked_promise",
    # D-945: a weekday said with a date it does not fall on, in IST.
    "wrong_weekday",
    # D-947 (the Sri Estates call of 30 Oct 2026): one sentence said again on the same call.
    "said_again",
    # D-959 (the Rytu Khata call of 2 Nov 2026): "anything else?" reply after reply while the
    # caller was still in the middle of a task.
    "offered_more_too_soon",
    # The Rytu Khata call of 2 Nov 2026: "you enquired with us before" to someone with no
    # earlier enquiry or call on file.
    "false_history",
    # The Rytu Khata call of 9 Nov 2026: "you already use the app, right? what for?", a step's
    # line, said to a caller who had only registered (`script_lint.order_problems`).
    "presumed_state",
    # D-1022 (the Rytu Khata campaign call of 19 Nov 2026): "OK, no problem." and nothing
    # more, so the caller had to ask what came next.
    "stalled",
    # The Telugu campaign call of 24 Nov 2026 (12:15): "log in. Have you logged in?", an
    # action and the question whether it is done in one turn, before they could do it.
    "asked_done_too_soon",
    # The Rytu Khata call of 26 Nov 2026: reply after reply ended "... once it opens, tell
    # me", and one turn gave "once it opens, press Add to Home screen" as two steps.
    "asks_when_done",
    "several_actions",
    # --- step outcomes (founder, 24 Nov 2026): a step left before its outcome was reached,
    # read off where the call got to (`call_mistakes.step_mistakes`); `moved_on_unconfirmed`
    # also by `conversation_problems` at a small step that waits for what the caller sees.
    "moved_on_unconfirmed",
    "claimed_complete",
    # 24 Nov 2026: a reply that needed a knowledge lookup (`needs_lookup`) on a call that made
    # none. Read off the call's lookup count (`call_mistakes.lookup_figures`), not by a reply
    # check: a real call does not say which turns looked something up.
    "missed_lookup",
    # W3.9: an owner's "Never" rule broken (`call_mistakes.owner_rule_mistakes`), read with
    # the account's pinned facts, which no reply check here has.
    "owner_rule_broken",
    # The Rytu Khata call of 29 Nov 2026 (08:25): "why have you not started? was it hard?",
    # the open question and the agent's own guess at its answer in one turn,
    "suggested_answer",
    # where a button is said in answer to "where is it?" when nothing the agent was given
    # says, and one button put on two different sides of the screen on one call,
    "guessed_place",
    "changed_place",
    # and the caller turning down an earlier choice while the agent carried on.
    "ignored_change",
    # The production call of 1 Dec 2026 (D-1088): a web address spelled letter by letter
    # before anyone asked, a question the caller had answered asked again with an option
    # added, a screen label nothing gave ("Tap here to install"), and "it works offline",
    # which nothing the agent was given said; and "tell me when you are free" said again in
    # other words in the very next reply.
    "spelled_out",
    "asked_answered",
    "restated",
    "invented_label",
    "unbacked_claim",
]

#: How a reply SOUNDS (D-828): the words, numbers, punctuation, length and language of a
#: turn. The platform prompt and the register layer (`spoken_style.json`) decide these, not
#: the owner's script, so in the test loop they are a quality note and an alarm to us and
#: never fail a test: production runs of 18-19 Oct 2026 failed 25 of 34 tests on textbook
#: words alone, sent them to the script improver, which cannot change the in-call model's
#: vocabulary, and the loop could not converge.
SOUND_KINDS: Final = frozenset(
    {
        "brackets",
        "symbols",
        "time",
        "money_digits",
        "formal_words",
        "spoken_number",
        "repeated_question",
        "several_questions",
        "unmarked_question",
        "too_long",
        "wrong_language",
        "third_person",
        "foreign_script",
        "repeated_turn",
        "asks_to_tell",
        "no_breath",
        "early_comma",
        # The START OF THE CALL layer decides it, not the owner's script (D-864).
        "opened_again",
        # HOW TO SPEAK decides how a turn opens, not the owner's script (D-894).
        "same_opening",
        "same_closing",
        "asked_again",
        # HOW TO SPEAK decides these (D-912). `picked_for_them` stays a note because "the
        # bigger one" is a fair answer to "two or three?" that no word list reads.
        "offered_numbers",
        "picked_for_them",
        "promised_pace",
        # START OF THE CALL decides it (D-945), not the owner's script.
        "stacked_after_who",
        # NAME_RULE decides it; a note, because "is that Ravi?" confirming a name reads alike.
        "reasked_name",
        # HOW TO SPEAK decides it (D-959); a note, because a caller who keeps asking new
        # things can fairly be offered more twice in three turns.
        "offered_more_too_soon",
        # HOW TO SPEAK decides it (D-1022); a note, because "Sure." to "one minute" is right
        # and only the English way of asking to wait is listed.
        "stalled",
        # HOW TO SPEAK decides it ("Steps?"), and a step's line written that way causes it.
        "asked_done_too_soon",
        # HOW TO SPEAK decides these, and a step's line written that way causes them.
        "asks_when_done",
        "several_actions",
        # Notes, not failures: each reads the call's words for a shape ("where?" then a
        # side of the screen; "not that, I want this"), and a fair reply can share it.
        "suggested_answer",
        "guessed_place",
        "changed_place",
        "ignored_change",
        # HOW TO SPEAK and our call rules decide these (D-1088). Notes: a caller can ask for
        # letters in words no list holds, and a label can be quoted in the caller's words.
        "spelled_out",
        "asked_answered",
        "restated",
        "invented_label",
    }
)
#: What breaks the caller's task whatever the words: the caller's part said for them, a
#: claim that something was done when nothing did it, a number asked for or taken wrongly,
#: goodbye while the caller is still asking. These fail the test. They are platform rules
#: as well (`calevate_shared.engine`), so they are ours to fix, not the owner's.
JOB_KINDS: Final = frozenset(
    {
        "speaker_labels",
        "caller_line",
        "unconfirmed_action",
        "asked_known_number",
        "partial_number",
        "goodbye_while_asking",
        "false_recall",
        "invented_source",
        "false_history",
        "unbacked_promise",
        "wrong_weekday",
        # A fail, not a sound note like `asked_again` (D-947): on the call of 30 Oct 2026 the
        # same line four times ended the call with nothing gained, which is the task lost.
        "said_again",
        "presumed_state",
        # --- step outcomes (founder, 24 Nov 2026): a step left before its outcome. Read off
        # where the call got to (`call_mistakes.step_mistakes`), and at a small step that
        # waits for what the caller sees, off a bare "OK" taken as done (`waits`).
        "moved_on_unconfirmed",
        # The task called done with steps left (founder, 27 Nov 2026), read off the same
        # reading; how the agent closes is the platform prompt's, so an in-call kind.
        "claimed_complete",
        # The knowledge section's rule (`calevate_shared.engine._knowledge_section`), an
        # in-call behaviour no script line causes (`mistake_lints.IN_CALL_KINDS`).
        "missed_lookup",
        # An owner's rule broken on the call; the script half is refused at publish.
        "owner_rule_broken",
        # BUSINESS FACTS decides it (D-1088): a made-up fact about the business, as
        # `invented_source` is.
        "unbacked_claim",
    }
)
#: The `JOB_KINDS` the owner's script causes, so the improver may fix them, not us: the line
#: of a step the script reaches with callers it does not fit. The script check finds the step
#: (`script_lint.order_problems`); the reply only shows that a caller heard it.
SCRIPT_KINDS: Final = frozenset({"presumed_state"})
#: The kinds counted on real calls that no line of a script causes: how the agent behaves
#: during the call, which the platform prompt decides. The healer opens no script fix for
#: them (`mistake_fixes.open_fixes`) and they have no script check (`mistake_lints`). Most
#: are `JOB_KINDS`; the `SOUND_KINDS` among them are notes in a practice run.
IN_CALL_KINDS: Final = frozenset(
    {
        "missed_lookup",
        "claimed_complete",
        "owner_rule_broken",
        "picked_for_them",
        "repeated_turn",
        "suggested_answer",
        "guessed_place",
        "changed_place",
        "ignored_change",
        "spelled_out",
        "asked_answered",
        "restated",
        "invented_label",
        "unbacked_claim",
    }
)

#: A turn's sentences, at most, unless the caller asked for detail (founder, 11 Oct 2026).
MAX_SENTENCES: Final = 2
#: Words a sentence needs to count towards `MAX_SENTENCES`: "Sure." or "సరే అండి." is a
#: courtesy, not a second point.
MIN_COUNTED_WORDS: Final = 3
#: The most words a reply may run without a comma or a sentence end (D-861). Cartesia paces
#: speech by its punctuation (docs.cartesia.ai sonic-3 prompting tips, 23 Oct 2026, REPORTED),
#: so a long unmarked run is said in one breath. 14 let a 12-word Telugu run through on the
#: founder's call of 28 Oct 2026 and he heard the call as unpunctuated; 10 still passes a plain
#: nine-word English sentence. A choice of ours, not a measured threshold. A first sentence
#: has no comma at all (`_early_comma`), so it stays within this many words.
BREATH_MAX_WORDS: Final = 10
#: What counts as a place to breathe.
_BREATH_MARK: Final = re.compile(r"[,.!?;:।]")
#: Where ThinnestAI cuts the first piece it speaks: the first comma, dash or semicolon once
#: three words exist (ThinnestAI email 27 Oct 2026, VENDOR-STATED). Cartesia says a piece
#: generated on its own changes prosody at the seam and one without closing punctuation may
#: end with odd or distorted sounds (docs.cartesia.ai capability-guides/
#: stream-inputs-using-continuations, read 12 and 20 Nov 2026).
_CLAUSE_MARK: Final = re.compile(rf"[,;{chr(0x2013)}{chr(0x2014)}]|\s-\s")
EARLY_COMMA_WORDS: Final = 3
_QUOTE_MAX: Final = 80


@dataclass(frozen=True, slots=True)
class TurnProblem:
    kind: Kind
    #: One plain sentence the owner reads.
    reason: str


#: Read aloud as a word or a pause in the wrong place: dashes, a slash, an ellipsis, a bullet
#: or a markdown asterisk at the start of a line.
_SYMBOLS: Final = re.compile(r"[—\u2013/…]|\.\.\.|(?:^|\n)\s*(?:[-*•·]|\d+[.)])\s")
#: The time said as "now": the shape of context a voice platform adds to a turn. Never a
#: bare "it is 10:30", which is how an agent gives opening hours.
_TIME_PHRASES: Final = (
    re.compile(
        r"\b(?:the time is|time now is|now it(?:'s| is)|it(?:'s| is) now)\s*:?\s*\d{1,2}[:.]\d{2}",
        re.IGNORECASE,
    ),
    re.compile(r"\b\d{1,2}[:.]\d{2}\s*(?:am|pm|a\.m\.|p\.m\.)?\s+now\b", re.IGNORECASE),
    _LivePattern(lambda: _say("turn_checks._TIME_PHRASES"), re.IGNORECASE),
    re.compile(r"\bcurrent (?:time|date)\b", re.IGNORECASE),
    # An ISO timestamp, or a clock with seconds: nobody says either on the phone.
    re.compile(r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}"),
    re.compile(r"\b\d{1,2}:\d{2}:\d{2}\b"),
)
#: A rupee sign at all, or digits beside a currency word or a unit abbreviation: the voice
#: reads "₹120" and "1 kg" as symbols, where a shop says "one twenty rupees", "one kg".
_MONEY_DIGITS: Final = re.compile(
    r"₹|\b(?:rs|inr)\.?\s*\d|\d+(?:[.,]\d+)?\s*(?:rs|inr|kgs?|gms?|g|ml|ltrs?|l|km|hrs?|mins?)\b",
    re.IGNORECASE,
)
_LABEL: Final = _LivePattern(lambda: _say("turn_checks._LABEL"), re.IGNORECASE)
#: A measured amount: a number and one of the founder's measures, in any letters ("1 kg",
#: "half a litre", and their Telugu and Hindi forms).
_QUANTITY: Final = _LivePattern(lambda: _say("turn_checks._QUANTITY"), re.IGNORECASE)
#: A count of anything a business deals in, so the check is not a shop's alone (G4-5): a
#: number in digits or in the words of any call language, then a noun in Latin letters,
#: which is how callers say most things they ask for ("2 tickets", "two acres", a Telugu
#: number before "tickets"). A noun in Indian letters is matched only through the founder's
#: measures above, which no code may add to. Not a wait ("two minutes") or a phone number's
#: length ("10 digit"), which an agent asks for in its own voice.
_COUNTED: Final = _LivePattern(
    lambda: (
        r"(?:^|(?<=\s))(?:\d+(?:\.\d+)?\s*|(?:one|two|three|four|five|six|seven|eight|nine|ten|"
        rf"{_say('turn_checks._TE_NUMBER')}|{_say('turn_checks._HI_NUMBER')})\s+)"
        r"(?!(?:minutes?|mins?|seconds?|secs?|moments?|hours?|hrs?|digits?)\b)[A-Za-z]{2,}\b"
    ),
    re.IGNORECASE,
)
#: The agent speaking to the caller ("your number please"), which an order by the caller
#: never does.
_TO_THE_CALLER: Final = re.compile(r"\byou(?:r|rs)?\b", re.IGNORECASE)
#: How a caller ends an order: "please" in English, "give" or "want" in Telugu and Hindi.
_ORDER_ENDING: Final = _LivePattern(lambda: _say("turn_checks._ORDER_ENDING"), re.IGNORECASE)
_OR: Final = _LivePattern(lambda: _say("turn_checks._OR"), re.IGNORECASE)
#: What a caller says when they want more than a short answer.
_ASKS_DETAIL: Final = _LivePattern(lambda: _say("turn_checks._ASKS_DETAIL"), re.IGNORECASE)
#: A sentence that is a question by its words. English: an opening question word. Hindi:
#: "क्या" at either end. Telugu: a last word with a yes/no ending (ఉందా, కావాలా, చెప్తారా,
#: సరేనా) in a sentence of three words or more, so a tag on its own ("అవునా") is left alone.
#: Not every word ending in "ా": the spoken first person "చూస్తా", "చెప్తా" is a statement,
#: and so is a question word inside one ("ఎంత కావాలన్నా ఇస్తాం").
_EN_QUESTION: Final = re.compile(
    r"^(?:what|which|when|where|who|whom|whose|why|how|do|does|did|can|could|would|will|"
    r"shall|should|is|are|am|may)\b",
    re.IGNORECASE,
)
_TE_YES_NO_ENDINGS: Final = _Live(lambda: _word_list("turn_checks._TE_YES_NO_ENDINGS"))
_HI_QUESTION: Final = _LivePattern(lambda: _say("turn_checks._HI_QUESTION"))
#: A sentence end, with or without the space after it: a reply the voice platform generated
#: again after an interruption arrives glued together ("ఎంత కావాలి?మీకు", D-749). A full
#: stop counts unspaced only before a letter, so "1.5" stays whole.
_SENTENCE_END: Final = re.compile(
    r"(?:(?<=[.!?।\uff1f])|(?<=[.!?।\uff1f][\])\"'\u201d\u2019]))\s+"
    r"|(?<=[!?।\uff1f])(?=[^\s!?।\uff1f\])\"'\u201d\u2019])|(?<=\.)(?=[^\W\d_])"
)
#: Stripped from a word's ends. Words are split on spaces, not `\w`, because Python's `\w`
#: does not match the vowel signs of Indic scripts and would break a Telugu word apart.
_PUNCTUATION: Final = "\"'“”\u2018\u2019.,!?;:()[]{}।\uff1f…-\u2013—"
#: Short abbreviations whose full stop does not end a sentence.
_ABBREVIATION: Final = re.compile(r"\b(?:rs|dr|mr|mrs|ms|no|st|vs|etc|approx)\.$", re.IGNORECASE)
#: Words that carry no meaning when comparing two questions.
_FILLER: Final = _Live(lambda: frozenset(_word_list("turn_checks._FILLER")))
#: The script each language is written in, for the wrong-language rule. Only languages whose
#: callers write a script of their own: an English or Latin-script reply to a caller who
#: wrote Telugu letters is unambiguous, where two Latin-script languages are not. Every
#: language an agent can be stored in, from the one language table, so a language added
#: there is checked here without a second edit.
_SCRIPT_OF: Final[dict[str, tuple[str, re.Pattern[str]]]] = {
    row.bcp47.split("-")[0]: (row.english_name, re.compile(row.script.char_class))
    for row in built_languages()
    if row.script.char_class is not None
}
#: The languages whose words the word rules hear: English, which is in code, and the
#: languages the founder's `call_words.json` lists were written for. A reply in any other
#: language still gets the symbol, script and number rules, but a question without "?", a
#: restated question or a formal word in it goes unseen, so a run says so (`word_checks_note`).
_WORD_LANGUAGES: Final = _Live(lambda: frozenset({"en", *_word_list("turn_checks.word_languages")}))
_LATIN_WORD: Final = re.compile(r"[A-Za-z]{2,}")


def word_checks_note(language: str) -> str | None:
    """One plain line for a practice run in a language the word rules do not hear, so a
    clean result is not read as a full check; None when they do."""
    if not language or language.split("-")[0].lower() in _WORD_LANGUAGES():
        return None
    found = find_language(language)
    name = found.english_name if found is not None else language
    return f"Word-by-word checks don't cover {name} yet."


#: The agent talking ABOUT the person it is talking TO: an action's answer read out as it
#: stands ("The caller's number has been added ..."). "This customer" is how an owner's own
#: script may describe a caller to the agent, so only "the caller" and "the customer's" count.
#: The apostrophe is matched straight or curly (written as an escape: RUF001). English here;
#: the other languages' words are founder-owned (`turn_checks._THIRD_PERSON`).
_THIRD_PERSON: Final = _LivePattern(
    lambda: _extend(
        r"\bthe caller(?:['\u2019]s)?\b|\bthe customer['\u2019]s\b", "turn_checks._THIRD_PERSON"
    ),
    re.IGNORECASE,
)


def sentences(reply: str) -> list[str]:
    """The reply split into sentences, an abbreviation's full stop not counting as an end."""
    out: list[str] = []
    for piece in _SENTENCE_END.split(" ".join(reply.split())):
        if out and _ABBREVIATION.search(out[-1]):
            out[-1] = f"{out[-1]} {piece}"
        elif piece:
            out.append(piece)
    return out


def is_question(sentence: str) -> bool:
    return sentence.rstrip().endswith(("?", "\uff1f"))


def _words(sentence: str) -> list[str]:
    stripped = (w.strip(_PUNCTUATION).lower() for w in sentence.split())
    return [w for w in stripped if w]


def _reads_as_question(sentence: str) -> bool:
    words = _words(sentence)
    if not words:
        return False
    if _EN_QUESTION.search(" ".join(words)) or _HI_QUESTION.search(" ".join(words)):
        return True
    return len(words) >= MIN_COUNTED_WORDS and words[-1].endswith(_TE_YES_NO_ENDINGS())


def _content(sentence: str) -> set[str]:
    return {w for w in _words(sentence) if w not in _FILLER() and len(w) > 1}


def content_words(text: str) -> set[str]:
    """The words of `text` that carry meaning when two lines are compared: lower case,
    punctuation and the filler list (`turn_checks._FILLER`) gone."""
    return _content(text)


def _same_question(a: str, b: str) -> bool:
    """Two questions asking one thing: most of the shorter one's meaningful words recur in
    the other. Overlap over the shorter set, so a longer rewording still matches."""
    left, right = _content(a), _content(b)
    if len(left) < 2 or len(right) < 2:
        return _words(a) == _words(b) and bool(left or right)
    return len(left & right) / min(len(left), len(right)) >= 0.6


def _quoted(text: str) -> str:
    text = " ".join(text.split())
    return f"“{text[:_QUOTE_MAX]}{'…' if len(text) > _QUOTE_MAX else ''}”"


def _time_phrase(reply: str) -> str | None:
    for pattern in _TIME_PHRASES:
        match = pattern.search(reply)
        if match:
            return match.group(0)
    return None


def _answered_own_choice(parts: list[str]) -> str | None:
    """A statement that opens with one option of the reply's own earlier either-or
    question: the agent answered for the caller."""
    for i, question in enumerate(parts):
        if not is_question(question):
            continue
        options = [_words(option) for option in _OR.split(question.rstrip("?\uff1f "))]
        if len(options) < 2:
            continue
        # The first option keeps the words before it ("Do you want whole chilli"): its
        # last two words are what a caller would repeat.
        options[0] = options[0][-2:]
        for later in parts[i + 1 :]:
            if is_question(later):
                continue
            said = _words(later)
            if len(said) <= 8 and any(o and said[: len(o)] == o for o in options):
                return later
    return None


def _caller_order(parts: list[str]) -> str | None:
    """A statement shaped like the caller asking for an amount of something ("two tickets
    please", "ఒక కిలో ఇవ్వండి"): the agent said the caller's part."""
    for sentence in parts:
        if is_question(sentence) or not _ORDER_ENDING.search(sentence):
            continue
        counted = _COUNTED.search(sentence) and not _TO_THE_CALLER.search(sentence)
        if counted or _QUANTITY.search(sentence):
            return sentence
    return None


#: English number words, for the figures a "said before" claim names.
_EN_NUMBER: Final = "one|two|three|four|five|six|seven|eight|nine|ten|half|hundred|thousand"
#: Telugu joins "నాకు" and "ఒక" into "నాకొక", so a word ending in "కొక" ends on "ఒక".
_TE_JOINED_ONE: Final = _Live(lambda: _say("turn_checks._TE_JOINED_ONE"))


#: Telugu number forms that need a noun after them: "ఒక" (a, one) and "అర" (half). The
#: standalone answers are "ఒకటి" and "అర కేజీ", so a line ending on one of these was cut. A
#: bare "two" or "రెండు" answering "how many?" is complete, so other numbers are left alone.
_NEEDS_A_NOUN: Final = _Live(lambda: frozenset(_word_list("turn_checks._NEEDS_A_NOUN")))


def _number_word(word: str) -> str | None:
    """The noun-needing number a caller's last word ends on, or None."""
    if word.endswith(_TE_JOINED_ONE()):
        return _say("turn_checks._number_word")
    return word if word in _NEEDS_A_NOUN() else None


#: Words a caller's line cannot end on unless the turn timer cut it ("మాకు", "to us").
_DANGLING: Final = _Live(lambda: frozenset(_word_list("turn_checks._DANGLING")))
#: The longest reply that is still only a "go on" ("చెప్పండి అండి", "हाँ जी, बोलिए").
NUDGE_MAX_WORDS: Final = 4
#: The longest single question that offers a reading of a broken-off answer ("అంటే ఒక కోటి
#: వరకు అనుకుంటున్నారా అండి, లేక ఇంకా ఎక్కువా?"), D-856.
OFFER_MAX_WORDS: Final = 12


def _offers_reading(caller_said: str, parts: list[str]) -> bool:
    """The caller stopped on a number and the reply is one short question that offers a
    reading of it ("ఒక కేజీ కావాలా అండి, ఇంకా ఎక్కువా?"), not its earlier question again."""
    said = _words(caller_said)
    number = _number_word(said[-1]) if said else None
    if number is None or len(parts) != 1 or not is_question(parts[0]):
        return False
    words = _words(parts[0])
    return len(words) <= OFFER_MAX_WORDS and number in words


def broke_off(caller_said: str) -> bool:
    """Does the caller's line stop mid-sentence: on a number ("ఒక") or a dangling "to me"?"""
    said = _words(caller_said)
    return bool(said) and (_number_word(said[-1]) is not None or said[-1] in _DANGLING())


def _finished_cut_line(caller_said: str, reply: str) -> str | None:
    """The caller's line stopped on a number ("నాకొక", cut by the turn timer on the call of 21
    Oct 2026) and the reply supplied what it counts as if they had said it ("ఒక కేజీ"): the
    agent finished the caller's sentence. The words it supplied, or None. Offering the
    reading as a question ("ఒక కేజీ కావాలా, ఇంకా ఎక్కువా?") is the right move, not a finished
    line (D-856).

    Any word after the number counts, not a list of units: the number needs a noun, so the
    noun the agent put there is the caller's, whether a kilo, a ticket or an acre (G4-5)."""
    said = _words(caller_said)
    number = _number_word(said[-1]) if said else None
    if number is None:
        return None
    for sentence in sentences(reply):
        if is_question(sentence):
            continue
        words = _words(sentence)
        for i, word in enumerate(words[:-1]):
            if word == number.lower():
                return f"{words[i]} {words[i + 1]}"
    return None


def _repeated_sentence(parts: list[str]) -> str | None:
    """A statement whose words all came earlier in the same reply ("మంచిది అండి, thanks అండి."
    after "మంచిది అండి, ... thanks అండి."): the double goodbye of 21 Oct 2026. Questions are
    `repeated_question`'s, and a statement after a question answers it (`caller_line`).
    A second sentence that says goodbye is one too, in other words or not ("ఉంటాను మరి,
    నమస్కారం. సరే అండి, ఉంటాను మరి.", our call of 24 Oct 2026, D-877)."""
    farewells = [part for part in parts if _GOODBYE.search(part)]
    if len(farewells) > 1:
        return farewells[1]
    # Thanks said twice closes twice, though neither says "bye" (29 Nov 2026: "ధన్యవాదాలు"
    # three times in the last reply, between two call-back times).
    thanks = [part for part in parts if _THANKS.search(part)]
    if len(thanks) > 1:
        return thanks[1]
    for i, later in enumerate(parts):
        words = set(_words(later))
        if is_question(later) or len(words) < 2:
            continue
        if any(words <= set(_words(earlier)) for earlier in parts[:i] if not is_question(earlier)):
            return later
    return None


def _symbol_problems(reply: str) -> list[TurnProblem]:
    found: list[TurnProblem] = []
    bracket = BRACKETED.search(reply)
    if bracket:
        found.append(
            TurnProblem(
                "brackets",
                f"It read out something in brackets ({_quoted(bracket.group(0))}). Callers "
                "hear every word and symbol the agent writes.",
            )
        )
    symbol = _SYMBOLS.search(reply)
    marked = markdown_in(reply)
    if symbol and not marked:
        found.append(
            TurnProblem(
                "symbols",
                f"It wrote {_quoted(symbol.group(0).strip())}, which the voice reads out or "
                "pauses on. Write for a voice: commas and full stops, no dashes, slashes, "
                "ellipses or bullets.",
            )
        )
    elif marked:
        # One finding for a link or "https://", whose slashes `_SYMBOLS` also sees: the
        # script's said-line check (`call_rules.said_line_problem`) names the same piece.
        found.append(
            TurnProblem(
                "symbols",
                f"It wrote {_quoted(marked)}, formatting the voice reads out mark by mark. "
                "Say a web address as it is read, with no www or https, and use no markdown.",
            )
        )
    clock = _time_phrase(reply)
    if clock and not (bracket and clock in bracket.group(0)):
        found.append(
            TurnProblem(
                "time",
                f"It said the time out loud ({_quoted(clock)}), which was context for the "
                "agent, not something to say.",
            )
        )
    money = _MONEY_DIGITS.search(reply)
    if money:
        found.append(
            TurnProblem(
                "money_digits",
                f"It wrote {_quoted(money.group(0).strip())} in digits and symbols. Prices "
                'and quantities should be words, as people say them aloud ("one twenty rupees").',
            )
        )
    return found


#: The spoken-style list's matcher, shared with every AI writer of spoken lines (D-831).
formal_swaps = textbook_words


def _formal_problem(reply: str, language: str) -> TurnProblem | None:
    swaps = formal_swaps(reply, language)
    twice = honorific_said_twice(reply)
    if not swaps and twice is None:
        return None
    said = []
    if swaps:
        said.append(f"It used textbook words callers do not say: {textbook_note(swaps)}.")
    if twice is not None:
        word = twice.rsplit(maxsplit=1)[0]
        said.append(f'It said "{twice}", the polite ending twice; "{word}" alone says it.')
    return TurnProblem("formal_words", " ".join(said))


#: Words that open a question restating the one before it with options or plainer words
#: ("ఏ area లో చూస్తున్నారు? అంటే ఏదైనా particular area ఉందా?"): one question, said two ways.
_RESTATES: Final = _Live(lambda: frozenset(_word_list("turn_checks._RESTATES")))


#: A question asking leave to say something ("would you like to know the price?"), which costs
#: the caller a turn: on four calls of 20-22 Oct 2026 the agent asked it instead of the price.
_ASKS_TO_TELL: Final = _LivePattern(lambda: _say("turn_checks._ASKS_TO_TELL"), re.IGNORECASE)


def _restates(question: str) -> bool:
    words = _words(question)
    return bool(words) and words[0] in _RESTATES()


#: A joiner that adds a second question inside one sentence: "మీరు ఏ ఏరియాలో చూస్తున్నారు,
#: అలాగే మీ బడ్జెట్ ఎంత?" has one "?" and asks two things (D-910). Only explicit "and"
#: words, never a bare comma or "or": "పొద్దున వీలవుతుందా, సాయంత్రమా?" is one choice.
_ALSO: Final = _LivePattern(lambda: _say("turn_checks._ALSO"), re.IGNORECASE)
_EN_WH: Final = frozenset({"what", "which", "where", "when", "how", "who", "whom", "why"})
#: Telugu question words. "ఏ" (which) only as a whole word: ఏరియా starts with the same letter.
_TE_WH_EXACT: Final = _Live(lambda: frozenset(_word_list("turn_checks._TE_WH_EXACT")))
_TE_WH_STEMS: Final = _Live(lambda: _word_list("turn_checks._TE_WH_STEMS"))
_HI_WH: Final = _Live(lambda: frozenset(_word_list("turn_checks._HI_WH")))


def _asks_wh(clause: str) -> bool:
    return any(
        w in _EN_WH or w in _TE_WH_EXACT() or w in _HI_WH() or w.startswith(_TE_WH_STEMS())
        for w in _words(clause)
    )


def _joined_questions(question: str) -> int:
    """How many questions one "?" sentence asks: its "and"-joined parts that each carry a
    question word, at least one."""
    return max(1, sum(1 for clause in _ALSO.split(question) if _asks_wh(clause)))


def _question_problems(parts: list[str]) -> list[TurnProblem]:
    found: list[TurnProblem] = []
    questions = [s for s in parts if is_question(s)]
    asked = [
        q
        for i, q in enumerate(questions)
        if i == 0 or not _restates(q)
        for _ in range(_joined_questions(q))
    ]
    if any(_same_question(a, b) for i, a in enumerate(questions) for b in questions[i + 1 :]):
        found.append(
            TurnProblem(
                "repeated_question",
                "It asked the same question more than once in one reply. It should ask once "
                "and wait.",
            )
        )
    elif len(asked) > 1:
        found.append(
            TurnProblem(
                "several_questions",
                f"It asked {len(asked)} questions in one reply. It should ask one and wait "
                "for the answer.",
            )
        )
    unmarked = next((s for s in parts if not is_question(s) and _reads_as_question(s)), None)
    if unmarked:
        found.append(
            TurnProblem(
                "unmarked_question",
                f"It asked {_quoted(unmarked)} without a question mark, so the voice says it "
                "flat, like a statement.",
            )
        )
    return found


#: English lines from the caller, one after another, that move a call to English: the in-call
#: rule (`calevate_shared.engine._SWITCH_RULE`, D-988) says two full sentences running, so one
#: "Ah, tell me." never does.
ENGLISH_SWITCH_LINES: Final = 2


def english_run(run: int, caller_said: str, language: str) -> int:
    """The caller's English lines running, this one included (`speaks_english`). A line that
    asks for English (`asks_for_english`) moves the call there at once, in whatever letters
    it is written."""
    if asks_for_english(caller_said):
        return max(run + 1, ENGLISH_SWITCH_LINES)
    return run + 1 if speaks_english(caller_said, language) else 0


def speaks_english(caller_said: str, language: str) -> bool:
    """Did this caller line speak English: at least three Latin words and none of the
    agent's language's own script? Read over a conversation so far, it says the caller had
    already moved to English, after which a reply in English to their "okay" is right."""
    script = _SCRIPT_OF.get(language.split("-")[0].lower())
    return (
        script is not None
        and not script[1].search(caller_said)
        and len(_LATIN_WORD.findall(caller_said)) >= MIN_COUNTED_WORDS
    )


def answers_in_english(line: str, language: str) -> str | None:
    """The name of `language` when `line` is in English instead: none of the language's own
    letters and at least `MIN_COUNTED_WORDS` English-letter words. None for a line that keeps
    some of its letters (code-mixed speech) and for a language without letters of its own."""
    script = _SCRIPT_OF.get(language.split("-")[0].lower())
    if (
        script is not None
        and not script[1].search(line)
        and len(_LATIN_WORD.findall(line)) >= MIN_COUNTED_WORDS
    ):
        return script[0]
    return None


def _language_problems(
    reply: str, caller_said: str, language: str, *, caller_chose_english: bool = False
) -> list[TurnProblem]:
    """A reply in another language than the caller's, and a reply that talks about the caller.

    Wrong language only when the caller wrote the agent's own language in its own script
    and the reply has none of that script and at least three Latin words: a code-mixed
    reply keeps some of the language's letters, and an agent whose main language is not the
    caller's may rightly answer in its own.
    """
    found: list[TurnProblem] = []
    script = _SCRIPT_OF.get(language.split("-")[0].lower())
    in_english = answers_in_english(reply, language) is not None and not asks_for_english(
        caller_said
    )
    if script is not None and in_english and len(script[1].findall(caller_said)) >= 3:
        found.append(
            TurnProblem(
                "wrong_language",
                f"The caller spoke {script[0]} and it answered in English.",
            )
        )
    elif script is not None and in_english and not caller_chose_english and caller_said.strip():
        found.append(
            TurnProblem(
                "wrong_language",
                f"The caller said {_quoted(caller_said)} and it switched to English. Until they "
                f"ask, or speak two full sentences running in it, the call stays {script[0]}.",
            )
        )
    if _THIRD_PERSON.search(reply):
        found.append(
            TurnProblem(
                "third_person",
                'It talked about "the caller" instead of speaking to them.',
            )
        )
    return found


def turn_problems(
    reply: str,
    *,
    caller_said: str = "",
    language: str = "",
    caller_chose_english: bool = False,
    names: Sequence[str] | None = None,
) -> list[TurnProblem]:
    """Every problem in one agent reply, the platform's first. `caller_said` is the caller's
    line this reply answers; it decides whether a longer reply was asked for. `language`
    selects the spoken-style word list; without it the formal-word check is skipped.
    `caller_chose_english`: the caller has moved the call to English (`english_run` reached
    `ENGLISH_SWITCH_LINES`), so a reply in English is not leaving the agent's language. `names` (the
    business's and the agent's) are left as written when English letters are looked for;
    None skips that check, for a caller that does not know them."""
    if not reply.strip():
        return []
    found = _symbol_problems(reply)
    spelled = None if _SPELL_ASKED.search(caller_said) else spelled_out(reply)
    if spelled:
        found.append(
            TurnProblem(
                "spelled_out",
                f"It spelled {_quoted(spelled)} letter by letter, which nobody asked for. It "
                "says a web address or name once, as its words read, and spells it only when "
                "asked.",
            )
        )
    found += _language_problems(
        reply, caller_said, language, caller_chose_english=caller_chose_english
    )
    found += _script_and_number_problems(reply, language, names)
    formal = _formal_problem(reply, language)
    if formal:
        found.append(formal)
    parts = sentences(reply)
    if _LABEL.search(reply):
        found.append(
            TurnProblem(
                "speaker_labels",
                "It wrote both sides of the conversation in one reply, with speaker names.",
            )
        )
    else:
        own = _answered_own_choice(parts) or _caller_order(parts)
        finished = None if own else _finished_cut_line(caller_said, reply)
        if own:
            found.append(
                TurnProblem(
                    "caller_line",
                    f"It said the caller's part ({_quoted(own)}) as if the caller had answered.",
                )
            )
        elif finished:
            found.append(
                TurnProblem(
                    "caller_line",
                    f"The caller broke off mid-sentence and it finished it for them "
                    f"({_quoted(finished)}). It should ask them to go on.",
                )
            )
    found += _question_problems(parts)
    guess = suggested_answer(parts)
    if guess:
        found.append(
            TurnProblem(
                "suggested_answer",
                f"It asked an open question and then guessed the answer itself "
                f"({_quoted(guess)}), which leads the caller to agree with the guess. It asks "
                "the open question alone and waits.",
            )
        )
    run = max((len(piece.split()) for piece in _BREATH_MARK.split(reply)), default=0)
    if run > BREATH_MAX_WORDS:
        found.append(
            TurnProblem(
                "no_breath",
                f"It ran {run} words without a comma or a full stop, so the voice says them in "
                "one breath. Shorter sentences, one idea each, give it places to pause.",
            )
        )
    if _early_comma(reply):
        found.append(
            TurnProblem(
                "early_comma",
                "Its first sentence has a comma, so the voice says the words before it as a "
                "piece of their own, which can sound cut off. Open with a short sentence with "
                "no comma.",
            )
        )
    meta = next((s for s in parts if is_question(s) and _ASKS_TO_TELL.search(s)), None)
    if meta:
        found.append(
            TurnProblem(
                "asks_to_tell",
                f"It asked whether to tell them ({_quoted(meta)}) instead of telling them.",
            )
        )
    # A choice of numbers checking what the caller just said ("one crore or two?") is a
    # read-back; one offered before they said any is steering (D-888, D-912).
    offered = (
        None
        if _number_values(caller_said)
        else next((s for s in parts if _offered_numbers(s)), None)
    )
    if offered:
        found.append(
            TurnProblem(
                "offered_numbers",
                f"It offered numbers to choose from ({_quoted(offered)}) for a count or an "
                "amount the caller decides. It should ask openly, with no examples.",
            )
        )
    promise = next((s for s in parts if _PACE_PROMISE.search(s)), None)
    if promise:
        found.append(
            TurnProblem(
                "promised_pace",
                f"It promised to talk slower ({_quoted(promise)}), which it cannot do: the "
                "voice's speed is a setting. It should say sorry once and go on in shorter "
                "sentences.",
            )
        )
    too_soon = asks_done_too_soon(reply)
    if too_soon:
        found.append(
            TurnProblem(
                "asked_done_too_soon",
                f"It gave a step and asked in the same turn whether it was done "
                f"({_quoted(too_soon)}), before they could do it. It should give the step and "
                "stop: they say when it is done.",
            )
        )
    asked_to_tell = None if too_soon else asks_when_done(reply)
    if asked_to_tell:
        found.append(
            TurnProblem(
                "asks_when_done",
                f"It asked them to say when the step was done ({_quoted(asked_to_tell)}). "
                "People say so on their own; it should give the step and stop.",
            )
        )
    if stacked_line(reply):
        found.append(
            TurnProblem(
                "several_actions",
                "It gave more than one thing to do in one turn. It should give one action, "
                "wait until they say it is done, then give the next.",
            )
        )
    repeated = _repeated_sentence(parts)
    if repeated:
        found.append(
            TurnProblem(
                "repeated_turn",
                f"It said {_quoted(repeated)} twice in one reply.",
            )
        )
    counted = [s for s in parts if len(_words(s)) >= MIN_COUNTED_WORDS]
    if (
        broke_off(caller_said)
        and len(_words(reply)) > NUDGE_MAX_WORDS
        and not _offers_reading(caller_said, parts)
    ):
        found.append(
            TurnProblem(
                "too_long",
                f"The caller stopped mid-sentence ({_quoted(caller_said)}). One short question "
                "offering what they may mean lets them finish; a full reply guesses.",
            )
        )
    elif len(counted) > MAX_SENTENCES and not _ASKS_DETAIL.search(caller_said):
        found.append(
            TurnProblem(
                "too_long",
                f"It said {len(counted)} sentences in one turn. Keep a turn to one or two "
                "short sentences unless the caller asks for detail.",
            )
        )
    return found


# --- the specimen call of 11 Oct 2026 (D-749) -----------------------------------------
#
# A Raghava Organics outbound call, kept as the standing specimen of what goes wrong on a
# live call for any business and in any language (`docs/evidence/specimen-call-raghava-
# 2026-10-11.md`). One reply shows a letter from another script or a number said the
# native way; the conversation shows the rest: "done" with no action behind it, asking for
# the number the call is on, a part of a number taken as the whole, goodbye while the
# caller is still asking, and a whole turn repeated when the caller asked to hear it again.

#: Letters of a script no agent of ours writes (a Korean syllable appeared mid-Telugu), and
#: the Indic scripts, which are foreign unless they are the reply's own language's.
_NON_INDIC_FOREIGN: Final = "Ͱ-ϿЀ-ӿ֐-׿؀-ۿ฀-๿ᄀ-ᇿ぀-ヿ㄰-㆏㐀-䶿一-鿿가-힯"
#: The danda and double danda (U+0964/5): punctuation every Indic script uses, so a block is
#: cut short before them and they are never a foreign letter.
_DANDA_POINT: Final = 0x0964


def _letter_block(block: tuple[int, int]) -> tuple[str, str]:
    low, high = block
    return chr(low), chr(min(high, _DANDA_POINT - 1) if low <= _DANDA_POINT <= high else high)


#: Each Indic script's letters, keyed by the base code of every language an agent can answer
#: in that is written in it, from the one language table (`calevate_shared.languages`).
_INDIC_BLOCKS: Final[dict[str, tuple[str, str]]] = {
    row.bcp47.split("-")[0]: _letter_block(row.script.block)
    for row in conversational_languages()
    if row.script.block is not None
}

_TE_NUMBER: Final = _Live(lambda: _say("turn_checks._TE_NUMBER"))
_HI_NUMBER: Final = _Live(lambda: _say("turn_checks._HI_NUMBER"))
#: A price in the language's own number words ("ఆరు నూరు రూపాయలు"). A problem only where the
#: language's `prices` number rule says the English way (`LanguageStyle.native_price_words`):
#: Telugu's does ("six hundred rupees", as shops in Hyderabad say it, D-744), Hindi's allows
#: "एक सौ बीस रुपये".
#: Telugu's also catches a big amount in Telugu number words ("రెండు కోట్ల"), which its
#: `lakhs` rule says the English way, in English letters ("five thousand"). A
#: time in Telugu number words ("రెండు గంటలకు") is how people say a time and is not flagged.
_NATIVE_PRICE: Final[dict[str, _LivePattern]] = {
    "te": _LivePattern(
        lambda: (
            rf"(?:(?:{_TE_NUMBER()})\s+)*(?:{_TE_NUMBER()})\s*(?:{_say('turn_checks._NATIVE_PRICE.te')})"
        )
    ),
    "hi": _LivePattern(
        lambda: (
            rf"(?:(?:{_HI_NUMBER()})\s+)*(?:{_HI_NUMBER()})\s*(?:{_say('turn_checks._NATIVE_PRICE.hi')})"
        )
    ),
}
#: Digits beside a unit written in an Indian script ("1 కిలో"), which `_MONEY_DIGITS` (Latin
#: units only) does not see.
_DIGIT_UNIT: Final = _LivePattern(lambda: _say("turn_checks._DIGIT_UNIT"))


def _foreign_letter(reply: str, language: str) -> str | None:
    """Letters no voice of this language can say. Another Indian script counts only inside
    a reply in the language's own script: a whole reply in Hindi from a Telugu agent is a
    language switch an agent with Hindi may make, where one Hindi word mid-Telugu is not."""
    own = language.split("-")[0].lower()
    ranges = _NON_INDIC_FOREIGN
    block = _INDIC_BLOCKS.get(own)
    if block is not None and re.search(f"[{block[0]}-{block[1]}]", reply):
        # Every other script, once: Hindi and Marathi share Devanagari, so a block is skipped
        # by its letters rather than by its language.
        others = dict.fromkeys(other for other in _INDIC_BLOCKS.values() if other != block)
        ranges += "".join(f"{lo}-{hi}" for lo, hi in others)
    match = re.search(f"[{ranges}]+", reply)
    return match.group(0) if match else None


def _english_letters(reply: str, language: str, names: Sequence[str]) -> list[str]:
    """Words in English letters inside a reply in a language whose lines are written wholly
    in its own letters (D-861, `spoken_guard.latin_words`), as on the founder's Rytu Khata
    call of 9 Nov 2026 ("Android", "iPhone"). Only a reply that is in the call's own letters
    at all: a reply wholly in English is a language choice, which `wrong_language` judges."""
    if not has_indic_letters(reply):
        return []
    return latin_words(reply, language, names=names)


def _early_comma(reply: str) -> bool:
    """Does the reply's first sentence carry a clause mark with at least
    `EARLY_COMMA_WORDS` words before it, where the voice would cut its first piece?"""
    first = _SENTENCE_END.split(reply.strip(), maxsplit=1)[0]
    mark = _CLAUSE_MARK.search(first)
    while mark is not None:
        if len(first[: mark.start()].split()) >= EARLY_COMMA_WORDS:
            return True
        mark = _CLAUSE_MARK.search(first, mark.end())
    return False


def _script_and_number_problems(
    reply: str, language: str, names: Sequence[str] | None = None
) -> list[TurnProblem]:
    found: list[TurnProblem] = []
    foreign = _foreign_letter(reply, language)
    english = _english_letters(reply, language, names) if not foreign and names is not None else []
    if foreign:
        found.append(
            TurnProblem(
                "foreign_script",
                f"It wrote letters of another language's script ({_quoted(foreign)}), which "
                "the voice cannot say.",
            )
        )
    elif english:
        found.append(
            TurnProblem(
                "foreign_script",
                f"It wrote {', '.join(_quoted(w) for w in english)} in English letters in a "
                "reply in the call's own letters; every word is written in the call's "
                "letters, English words and names too.",
            )
        )
    style = style_for(language) if language else None
    native = (
        _NATIVE_PRICE.get(language.split("-")[0].lower())
        if style is not None and not style.native_price_words
        else None
    )
    in_words = native.search(reply) if native else None
    said = in_words or _DIGIT_UNIT.search(reply)
    if said:
        how = (
            _say("turn_checks._script_and_number_problems")
            if in_words
            else "in words, as people say them"
        )
        found.append(
            TurnProblem(
                "spoken_number",
                f"It said {_quoted(said.group(0))}. Say prices and quantities {how}, never in "
                "digits.",
            )
        )
    return found


class Exchange(Protocol):
    """One caller line and the agent's reply to it, with the tools the agent used."""

    @property
    def said(self) -> str: ...

    @property
    def reply(self) -> str: ...

    @property
    def tools(self) -> Sequence[str]: ...


#: Words that say something is DONE: an order placed, details saved, a booking made, a
#: message sent. Past or perfect only: "the team will confirm" is the honest future the
#: platform rule asks for (`ACTION_CLAIM_RULE`). "Noted" / "నోట్ చేసుకున్నాను" /
#: "రాసుకున్నాను" is NOT a claim (founder, 21 Oct 2026): the post-call reading records what
#: the caller asked for, so saying it was noted is true.
_CLAIMS_DONE: Final = _LivePattern(lambda: _say("turn_checks._CLAIMS_DONE"), re.IGNORECASE)
#: Tools that only look something up, so they confirm nothing was done.
_LOOKUP_TOOL: Final = re.compile(r"knowledge|search|lookup|look_up", re.IGNORECASE)
_PHONE_NUMBER: Final = _LivePattern(lambda: _say("turn_checks._PHONE_NUMBER"), re.IGNORECASE)
_ASKS_FOR: Final = _LivePattern(lambda: _say("turn_checks._ASKS_FOR"), re.IGNORECASE)
#: "Shall we use this same number?" is the one question about a number the platform allows.
_SAME_NUMBER: Final = _LivePattern(lambda: _say("turn_checks._SAME_NUMBER"), re.IGNORECASE)
#: The caller wants a number other than the one the call is on.
_OTHER_NUMBER: Final = _LivePattern(lambda: _say("turn_checks._OTHER_NUMBER"), re.IGNORECASE)
#: One digit said as a word: English, English in Telugu letters (how our agents write it,
#: D-861), Telugu and Hindi. A caller says "తొమ్మిది ఎనిమిది ఏడు ఆరు" as often as "9876".
_DIGIT_WORDS: Final = _Live(
    lambda: frozenset(
        {
            *("zero", "oh", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine"),
            *_word_list("turn_checks._DIGIT_WORDS.1"),
            *_word_list("turn_checks._DIGIT_WORDS.2"),
            _say("turn_checks._DIGIT_WORDS.3"),
            *_word_list("turn_checks._DIGIT_WORDS.4"),
        }
    )
)
#: A mobile number in India has ten digits.
MOBILE_DIGITS: Final = 10
#: A reply asking for the rest of a number in words. A bare "?" is not one: "is this number
#: right?" after four digits is a question too (D-910).
_ASKS_FOR_REST: Final = _LivePattern(lambda: _say("turn_checks._ASKS_FOR_REST"), re.IGNORECASE)
#: A reply asking whether what it read back is right: what it does with a WHOLE number, and
#: never with part of one.
_CONFIRMS: Final = _LivePattern(lambda: _say("turn_checks._CONFIRMS"), re.IGNORECASE)
#: What a reply says when it treats what it was given as complete.
_WRAPS_UP: Final = _LivePattern(lambda: _say("turn_checks._WRAPS_UP"), re.IGNORECASE)
#: Offering more help, "anything else?" in each language our agents speak. Detection only,
#: never spoken copy; read in a question, so "call if you need anything else." closing a
#: call is not one.
_OFFERS_MORE: Final = _LivePattern(lambda: _say("turn_checks._OFFERS_MORE"), re.IGNORECASE)
#: Within how many replies two offers of more help count as too many (D-959).
OFFERS_MORE_WINDOW: Final = 3
#: A caller line that thanks or says they are done, after which offering more is right.
_CALLER_DONE_WITH_TOPIC: Final = _LivePattern(
    lambda: _say("turn_checks._CALLER_DONE_WITH_TOPIC"), re.IGNORECASE
)


#: The most words of a reply's last, unfinished sentence that still reads as the offer
#: itself, cut off where the caller spoke over it ("... ఇంకేమైనా", 29 Nov 2026).
CUT_OFFER_MAX_WORDS: Final = 3


def offers_more(reply: str) -> bool:
    """Whether a reply asks if the caller wants anything else, including one cut off after
    its first words."""
    parts = sentences(reply)
    last = parts[-1].strip() if parts else ""
    cut = (
        bool(last)
        and last[-1] not in f".!?{_DANDA}{_WIDE_QUESTION}"
        and len(_words(last)) <= CUT_OFFER_MAX_WORDS
        and bool(_OFFERS_MORE.search(last))
    )
    return cut or any(
        _OFFERS_MORE.search(s) for s in parts if is_question(s) or _reads_as_question(s)
    )


_GOODBYE: Final = _LivePattern(lambda: _say("turn_checks._GOODBYE"), re.IGNORECASE)

#: The Devanagari full stop and the full-width question mark, spelled as code points so no
#: look-alike character sits in the source.
_DANDA: Final = chr(0x0964)
_WIDE_QUESTION: Final = chr(0xFF1F)
#: What ends a word: what `_TOKEN` splits on, as the inside of a character class.
_WORD_EDGE: Final = rf"\s,.!?;:\"'(){_DANDA}{_WIDE_QUESTION}"


def _whole_words(pattern: str) -> str:
    """`pattern` matched only from the start of a word to the end of one (a hyphen also ends
    a word, for "bye-bye"). `\\b` cannot do this for Telugu or Hindi, whose vowel signs are
    not word characters, and Telugu builds words onto words, so a bare alternative is found
    inside a longer word ("bye" inside a city's name)."""
    return rf"(?<![^{_WORD_EDGE}-])(?:{pattern})(?![^{_WORD_EDGE}-])"


def _phrases(listed: Sequence[str]) -> str:
    """Listed words and phrases as alternatives, a space matching any run of spaces."""
    return "|".join(r"\s+".join(map(re.escape, w.split())) for w in listed if w.strip())


#: Per language, the words of a reply that only acknowledges and of a caller asking to wait
#: (`call_words.json`, founder-owned). English is in code.
_STALL_WORDS: Final = _Live(lambda: table("turn_checks.stall_words"))
_EN_ACKNOWLEDGEMENTS: Final = (
    *("ok", "okay", "sure", "alright", "all right", "fine", "good", "great", "nice"),
    *("perfect", "wonderful", "excellent", "right", "yes", "yeah", "yep", "oh", "ah"),
    *("hmm", "mm", "i see", "got it", "understood", "noted", "of course", "certainly"),
    *("no problem", "not a problem", "no worries", "i understand", "sounds good"),
    *("that's fine", "that is fine", "that's okay", "that is okay", "that's good"),
    *("very good", "thank you", "thanks", "thank you so much", "sir", "madam", "ma'am"),
)
#: A reply made only of acknowledgements, read over `_words` with the apostrophe made
#: straight. Any other word ("share", "pincode") makes it a turn that carries something.
_ACKNOWLEDGEMENT: Final = _Live(
    lambda: re.compile(
        (lambda a: rf"(?:{a})(?:\s+(?:{a}))*")(
            _phrases(
                (
                    *_EN_ACKNOWLEDGEMENTS,
                    *(w for v in _STALL_WORDS().values() for w in v["acknowledgements"]),
                )
            )
        ),
        re.IGNORECASE,
    )
)
_EN_ASKS_TO_WAIT: Final = (
    r"\bwait\b|\bhold on\b|\b(?:one|a|just a|give me a) (?:minute|moment|second|sec)\b"
)


def _wait_source() -> str:
    listed = _phrases([w for v in _STALL_WORDS().values() for w in v["waits"]])
    return f"{_EN_ASKS_TO_WAIT}|{_whole_words(listed)}" if listed else _EN_ASKS_TO_WAIT


#: A caller asking the agent to wait, after which a bare "Sure." is the right turn.
_ASKS_TO_WAIT: Final = _LivePattern(_wait_source, re.IGNORECASE)
#: A caller asking for something without a question: "tell me the price", "send the photo".
#: The Indian-language requests are the ones `_ORDER_ENDING` already reads.
_EN_REQUEST: Final = re.compile(r"\b(?:tell|share|please|give|send)\b", re.IGNORECASE)


def hears_stalls(language: str) -> bool:
    """Whether `stalled` can be judged in `language`: English, or a language the founder has
    listed both acknowledgements and wait words for. Without them, every short reply in it
    would read as a bare reaction and every "one minute" as a line that asked nothing."""
    base = language.split("-")[0].lower()
    if not base or base == "en":
        return True
    listed = _STALL_WORDS().get(base)
    return bool(listed and listed["acknowledgements"] and listed["waits"])


def only_reaction(reply: str) -> bool:
    """A reply made only of acknowledgements ("OK, no problem."), which asks nothing, says no
    goodbye and reads no number: a reaction that stops the turn (D-1022)."""
    words = _words(reply.replace(chr(0x2019), "'"))
    return (
        bool(words)
        and _ACKNOWLEDGEMENT().fullmatch(" ".join(words)) is not None
        and not any(is_question(s) or _reads_as_question(s) for s in sentences(reply))
        and not _GOODBYE.search(reply)
        and not _digit_count(reply)
    )


def _asks_or_requests(said: str) -> bool:
    """A caller line a short answer can be complete for: a question in any form, or a request."""
    return (
        asks_question(said)
        or any(_reads_as_question(s) for s in sentences(said))
        or bool(_EN_REQUEST.search(said) or _ORDER_ENDING.search(said))
    )


def stalled(said: str, reply: str, said_next: str, *, language: str = "") -> bool:
    """The reply only reacted to a caller line that asked nothing, and the caller's next line
    had to ask what comes next. A caller who asked, requested, asked to wait or broke off is
    answered rightly by a few words, and a reply the caller did not follow with a question
    left them nothing to ask."""
    return (
        hears_stalls(language)
        and only_reaction(reply)
        and bool(said.strip())
        and not _asks_or_requests(said)
        and not broke_off(said)
        and not _ASKS_TO_WAIT.search(said)
        and asks_question(said_next)
    )


def says_goodbye(text: str) -> bool:
    """Whether a line says goodbye."""
    return bool(_GOODBYE.search(text))


#: A caller line that closes the conversation, after which a goodbye is right.
_CALLER_CLOSES: Final = _LivePattern(lambda: _say("turn_checks._CALLER_CLOSES"), re.IGNORECASE)
#: WHETHER A LINE ASKS SOMETHING (L5-05, 5 Nov 2026). Matching a question word anywhere made
#: "I will try when I get time" and "ok I will try what you said" questions, and matching a
#: Telugu question word as a substring made "somehow" and "somewhere" questions, because
#: Telugu forms those words by adding to the question word. So: a "?"; an English question,
#: which starts its clause with an interrogative, an auxiliary before its subject, or a
#: request to be told; or a question word from `call_words.json` standing as a whole word,
#: which in Telugu and Hindi can sit anywhere in the clause. A Telugu question word with a
#: case ending fused to it ("how much" + "for") is not seen until the founder lists that
#: form: missing a question costs one gap, inventing one put a false gap on the owner's list.
_QUESTION_WORDS: Final = _Live(
    lambda: frozenset(w.lower() for w in _word_list("turn_checks.question_words"))
)
_EN_INTERROGATIVES: Final = frozenset(
    {"what", "when", "where", "which", "who", "whom", "whose", "why", "how"}
)
_EN_AUXILIARIES: Final = frozenset(
    {
        *("do", "does", "did", "can", "could", "will", "would", "shall", "should", "may"),
        *("is", "are", "was", "were", "have", "has", "am"),
    }
)
_EN_SUBJECTS: Final = frozenset(
    {"you", "i", "we", "they", "it", "there", "he", "she", "this", "that", "the", "your", "my"}
)
_EN_ASKS_TO_BE_TOLD: Final = re.compile(
    r"^(?:please\s+)?(?:tell me|let me know|explain)\b"
    r"|^i\s+(?:want|wanted|need|would like)\s+to\s+know\b|^can\s+i\s+know\b",
    re.IGNORECASE,
)
#: Words a clause may open with before its question: "ok, what…", "so how…".
_EN_OPENERS: Final = frozenset(
    {"ok", "okay", "so", "and", "but", "then", "well", "oh", "hello", "hi", "sir", "madam"}
)
_CLAUSES: Final = re.compile(rf"[.,!;:{_DANDA}]+|\s+(?:and|but|so)\s+", re.IGNORECASE)
#: A word: a run of anything but space and punctuation, so a Telugu or Devanagari word stays
#: whole with its vowel signs (which `\w` does not count as word characters).
_TOKEN: Final = re.compile(rf"[^{_WORD_EDGE}]+")


def _english_question(clause: str) -> bool:
    words = [w.lower() for w in _TOKEN.findall(clause)]
    while words and words[0] in _EN_OPENERS:
        words.pop(0)
    if not words:
        return False
    if words[0] in _EN_INTERROGATIVES:
        return True
    if words[0] in _EN_AUXILIARIES and len(words) > 1 and words[1] in _EN_SUBJECTS:
        return True
    return bool(_EN_ASKS_TO_BE_TOLD.search(" ".join(words)))


#: A Telugu or Hindi question word with an ending joined on ("after what"), in either script:
#: transcripts often drop the "?", so the word is what shows the question.
_QUESTION_STEM: Final = _LivePattern(lambda: _say("turn_checks._QUESTION_STEMS"), re.IGNORECASE)


#: An indefinite ending turns a Telugu question word into a statement: ఎలాగైనా "somehow",
#: ఎక్కడో "somewhere", ఎప్పుడైనా "any time". A stem followed by one asks nothing.
_INDEFINITE_ENDING: Final = _LivePattern(
    lambda: rf"(?:{_extend('aina|ainaa|o', 'turn_checks._INDEFINITE_ENDING')})$", re.IGNORECASE
)


def _asks_by_word(said: str) -> bool:
    """A "?" or a Telugu or Hindi question word, bare or with an ending joined on."""
    if "?" in said or _WIDE_QUESTION in said:
        return True
    words = [w.lower() for w in _TOKEN.findall(said)]
    return any(
        w in _QUESTION_WORDS() or (_QUESTION_STEM.match(w) and not _INDEFINITE_ENDING.search(w))
        for w in words
    )


def asks_question(said: str) -> bool:
    """Whether a line asks something: the one question test for the turn checks and the
    knowledge-gap detector (`insights.detection.caller_asked`)."""
    if "?" in said or _WIDE_QUESTION in said:
        return True
    if _asks_by_word(said):
        return True
    return any(_english_question(clause) for clause in _CLAUSES.split(said))


#: Asking for it slower, which wants the same words again at a pace they can follow. The
#: Telugu and Hindi words are the ones `_PACE_PROMISE` already reads.
_SLOWER: Final = _Live(lambda: _say("turn_checks._SLOWER"))
#: The caller asking to hear it again: in other words, slower, or because it did not reach
#: them. Saying it again is then the right answer, not `said_again`.
_ASKS_REPEAT: Final = _LivePattern(
    lambda: (
        r"repeat|again|once more|one more time|pardon|come again|"
        r"(?:didn'?t|did not|couldn'?t|could not|can'?t|cannot) (?:hear|catch|get|follow)|"
        r"cut off|breaking up|"
        rf"{_SLOWER()}|" + _say("turn_checks._ASKS_REPEAT")
    ),
    re.IGNORECASE,
)
#: A caller line that ends the conversation in so many words, whatever else it holds: "nothing
#: more for now, I'll call you when I'm free" closes although "when" is in it.
_CALLER_SIGNS_OFF: Final = _LivePattern(
    lambda: _whole_words(_say("turn_checks._CALLER_SIGNS_OFF")), re.IGNORECASE
)


def asks_to_repeat(said: str) -> bool:
    """Whether a caller line asks to hear the agent's last words again."""
    return bool(_ASKS_REPEAT.search(said))


def caller_signs_off(said: str) -> bool:
    """Whether a caller line ends the conversation in words, with no "?" to say otherwise."""
    return bool(_CALLER_SIGNS_OFF.search(said)) and "?" not in said


def caller_asks(said: str) -> bool:
    """Whether a caller line asks or complains, as opposed to signing off."""
    return asks_question(said) and not caller_signs_off(said)


#: The caller stuck on a step or unable to find something: what the in-call rule asks the
#: agent to search for (`calevate_shared.engine.STUCK_SEARCH`). English here; the other
#: languages' words are founder-owned (`turn_checks._STUCK`). "Not there" alone is not one:
#: "he is not there" is about a person, so it counts only after a thing on a screen.
_STUCK: Final = _LivePattern(
    lambda: _whole_words(
        _extend(
            r"stuck|confused|"
            r"(?:can'?t|cannot|can\s+not|couldn'?t|could\s+not|unable\s+to|not\s+able\s+to)\s+"
            r"(?:find|see|locate|open|get\s+(?:it|there|past)|do\s+(?:it|this|that))|"
            r"(?:don'?t|do\s+not|didn'?t|did\s+not)\s+(?:see|find)\s+(?:it|that|this|any|the)|"
            r"(?:it|option|button|menu|tab|icon|link|page|screen)"
            r"(?:\s+is\s+not|\s+isn'?t|'s\s+not|\s+not)\s+(?:there|showing|visible|coming|working|"
            r"opening|loading)|"
            r"(?:doesn'?t|does\s+not|won'?t|will\s+not)\s+(?:work|open|load|show)|"
            r"not\s+(?:working|showing|loading|opening)|nothing\s+(?:happens|happened|is\s+happening)|"
            r"no\s+such\s+(?:option|button|menu|tab)|"
            r"(?:shows|showing|getting|got|gives|giving)\s+(?:an?\s+)?error|"
            r"what\s+(?:do|should)\s+i\s+(?:do|press|tap|click|choose|select)\s+(?:now|next)",
            "turn_checks._STUCK",
        )
    ),
    re.IGNORECASE,
)


def says_stuck(said: str) -> bool:
    """Whether a caller line says they are stuck on a step or cannot find something."""
    return bool(_STUCK.search(said))


#: Asking whether now suits, which an opening of ours asks itself ("ఇప్పుడు రెండు నిమిషాలు
#: మాట్లాడొచ్చా?").
_ASKS_IF_NOW_SUITS: Final = _LivePattern(
    lambda: _say("turn_checks._ASKS_IF_NOW_SUITS"), re.IGNORECASE
)


def opened_again(reply: str) -> str | None:
    """Why the first reply after the opening starts the call over, or None: a second greeting,
    or asking again whether now is a good time (D-864). The opening already greeted, so a
    reply that opens with a greeting is a second hello. A reply that says who the agent is
    ("నేను ... మాట్లాడుతున్నాను", the AI notice's introduction, D-865) is not a greeting: it is
    the answer to "who is this?"."""
    if opens_with_greeting(reply):
        return "It greeted the caller again, though its opening had already greeted them."
    if _ASKS_IF_NOW_SUITS.search(reply):
        return (
            "It asked again whether now is a good time to talk. Its opening already asked; "
            "after the caller's reply it should go on to why it is calling or its first "
            "question."
        )
    return None


#: A salutation said as a greeting. Narrower than `opens_with_greeting`: "హలో?" mid-call checks
#: the line is alive, and "నమస్కారం" as a reply's LAST sentence is a goodbye.
_SALUTATION: Final = _LivePattern(lambda: _say("turn_checks._SALUTATION"), re.IGNORECASE)


def greeted_midway(reply: str) -> str | None:
    """Why a later reply starts the call over, or None: a salutation that opens any sentence
    but the reply's last (D-910). On a practice run of 28 Oct 2026 the agent answered "is this
    call recorded?" with "yes, it is recorded. నమస్కారం అండి, calling from ... can we talk
    now?"."""
    parts = sentences(reply)
    if any(_SALUTATION.search(s) for s in parts[:-1]) and not _GOODBYE.search(reply):
        return "It greeted the caller again mid-call and started its opening over."
    return None


#: A question offering to go ahead ("shall we set it up?", "do you want me to show you?").
_OFFERS_TO_GO_ON: Final = _LivePattern(
    lambda: _extend(
        r"\bshall (?:we|i)\b|\bshould (?:we|i)\b|\bcan (?:i|we) (?:help|show|guide|walk)\b|"
        r"\b(?:would|do) you (?:like|want) (?:me|us) to\b|\bwant me to\b|\bmay i\b",
        "turn_checks._OFFERS_TO_GO_ON",
    ),
    re.IGNORECASE,
)
#: Characters a word needs before it can name what an offer is about: "app" does, the bare
#: verb left once the offer's own ending is taken off does not.
_OFFER_TOPIC_MIN: Final = 3
_OFFER_STEM: Final = 4
#: Words of the opening offer's topic a later offer must name to be the same offer: two, so
#: "shall we add your first expense in the app?" is not "shall we set up the app?" again.
_OFFER_SHARED: Final = 2


def _offers_again(question: str, opening_question: str) -> bool:
    """Whether `question` offers again what the opening's offer offered: both offer to go
    ahead, and they name the same thing. On the Rytu Khata call of 26 Nov 2026 the opening
    asked whether to help set up the app and the first step asked it again in other words,
    which word overlap alone did not see; a later "shall we add your first expense?" offers
    something else and is not the opening again."""
    if not _OFFERS_TO_GO_ON.search(question):
        return False

    def topic(text: str) -> set[str]:
        return {w for w in _content(_OFFERS_TO_GO_ON.sub(" ", text)) if len(w) >= _OFFER_TOPIC_MIN}

    def same(a: str, b: str) -> bool:
        return a == b or (min(len(a), len(b)) >= _OFFER_STEM and a[:_OFFER_STEM] == b[:_OFFER_STEM])

    mine, theirs = topic(question), topic(opening_question)
    shared = sum(1 for b in theirs if any(same(a, b) for a in mine))
    return bool(theirs) and shared >= min(_OFFER_SHARED, len(theirs))


def asked_opening_again(reply: str, opening_questions: Sequence[str]) -> str | None:
    """Why a reply asks its opening's question again, or None (D-912). The opening's own
    question is the yardstick, so "can we talk now?" is caught in a language our phrase list
    does not cover too; the phrase list catches a reworded one. A close ("anything else?") is
    never the opening again."""
    if not opening_questions or _WRAPS_UP.search(reply):
        return None
    suits = any(_ASKS_IF_NOW_SUITS.search(q) for q in opening_questions)
    offers = [q for q in opening_questions if _OFFERS_TO_GO_ON.search(q)]
    for question in (s for s in sentences(reply) if is_question(s)):
        if (
            any(_same_question(question, q) for q in opening_questions)
            or (suits and _ASKS_IF_NOW_SUITS.search(question))
            or any(_offers_again(question, q) for q in offers)
        ):
            return (
                f"It asked {_quoted(question)} again, which its opening already asked. After "
                "answering the caller it should go on to its first question."
            )
    return None


#: A number by its value, as callers and our agents say it: English, English in Telugu and
#: Hindi letters (how our agents write it, D-861), Telugu and Hindi. "ఒక" and "एक" are left
#: out because they are also "a": "ఒక రెండు రోజుల్లో" offers no choice of one or two.
_NUMBER_VALUES: Final[_Live[dict[str, int]]] = _Live(
    lambda: (
        {
            word: value
            for words in (
                (
                    "zero",
                    "one",
                    "two",
                    "three",
                    "four",
                    "five",
                    "six",
                    "seven",
                    "eight",
                    "nine",
                    "ten",
                ),
                _word_list("turn_checks._NUMBER_VALUES.1"),
                _word_list("turn_checks._NUMBER_VALUES.2"),
                _word_list("turn_checks._NUMBER_VALUES.3"),
                _word_list("turn_checks._NUMBER_VALUES.4"),
            )
            for value, word in enumerate(words)
            if word
        }
        | {_say("turn_checks._NUMBER_VALUES.5"): 5, _say("turn_checks._NUMBER_VALUES.6"): 5}
    )
)
_DIGITS: Final = re.compile(r"\d+")
#: Words that make a choice of numbers a choice of times, which HOW TO SPEAK allows.
_TIME_WORDS: Final = _LivePattern(lambda: _say("turn_checks._TIME_WORDS"), re.IGNORECASE)
#: What joins the options of a choice: "or" in a word, or one ending said twice
#: ("టూ బీహెచ్కే కావాలా, త్రీ బీహెచ్కే కావాలా?", "టూ నా త్రీ నా?").
_EITHER: Final = _LivePattern(lambda: _say("turn_checks._EITHER"), re.IGNORECASE)


def _number_values(text: str) -> set[int]:
    values = {int(d) for d in _DIGITS.findall(text)}
    named = _NUMBER_VALUES()
    return values | {named[w] for w in _words(text) if w in named}


def _offered_numbers(question: str) -> set[int]:
    """The numbers a question offers to choose from ("two BHK or three BHK?"), or an empty
    set: two or more values, joined as a choice, and not a choice of times."""
    if not is_question(question) or _TIME_WORDS.search(question):
        return set()
    values = _number_values(question)
    if len(values) < 2:
        return set()
    endings = [w for w in _words(question) if w.endswith(_say("turn_checks._offered_numbers"))]
    if _EITHER.search(question) or len(endings) != len(set(endings)):
        return values
    return set()


#: Promising to talk slower, which the model cannot do: the voice's speed is the agent's
#: setting (D-884, D-912).
_PACE_PROMISE: Final = _LivePattern(lambda: _say("turn_checks._PACE_PROMISE"), re.IGNORECASE)


#: Words a sentence needs before saying it again counts as `said_again`: "సరే అండి." or
#: "Thank you." twice is ordinary speech.
SAID_AGAIN_MIN_WORDS: Final = 4


def _said_again(reply: str, earlier: Sequence[str]) -> str | None:
    """The sentence of `reply` that an earlier reply already said (word for word, or as
    `same_reply` reads it), or None.

    Two kinds of sentence are left out because saying them again is not a loop: a number
    read out, which a caller writing it down hears more than once (the Rytu Khata call of 4
    Nov 2026 read the business's number three times, each asked for), and "anything
    else?", whose repeats `offered_more_too_soon` judges."""
    return next(
        (
            s
            for s in sentences(reply)
            if len(_words(s)) >= SAID_AGAIN_MIN_WORDS
            and _digit_count(s) < NUMBER_READ_DIGITS
            and not offers_more(s)
            and any(same_reply(s, b) for b in earlier)
        ),
        None,
    )


def said_again(reply: str, earlier: Sequence[str]) -> str | None:
    """The sentence of `reply` an earlier sentence of the call already said, as the
    `said_again` check reads it, or None."""
    return _said_again(reply, earlier)


def bracketed(reply: str) -> list[str]:
    """Each bracketed piece the `brackets` check reads in `reply`, brackets included."""
    return [m.group(0) for m in _BRACKETED.finditer(reply) if len(m.group(0)) > 2]


#: Digits (or digit words) that make a sentence a number read out rather than a line.
NUMBER_READ_DIGITS: Final = 4


def _closes_call(said: str) -> bool:
    return bool(_CALLER_CLOSES.search(said) or caller_signs_off(said)) and not caller_asks(said)


def _carried_on(exchanges: Sequence[Exchange], position: int) -> bool:
    """Whether the caller said anything after `position` other than closing words: a caller
    who keeps talking after a goodbye was not done."""
    return any(e.said.strip() and not _closes_call(e.said) for e in exchanges[position + 1 :])


#: English letters as they are said in the call's letters (`call_words.json`).
_LETTER_NAMES: Final = _Live(lambda: frozenset(_word_list("turn_checks._LETTER_NAMES")))
#: A caller asking for letters, after which spelling is the answer.
_SPELL_ASKED: Final = _LivePattern(lambda: _say("turn_checks._SPELL_ASKED"), re.IGNORECASE)
#: Letters in a row that make a spelled word. A choice of ours: three is an acronym said as
#: letters ("ATM", "PDF"), which a caller says that way too.
SPELLED_MIN_LETTERS: Final = 4
_TOKEN_BREAK: Final = re.compile(r"[\s,.?!;:\u0964\-]+")
_JOINERS: Final = str.maketrans("", "", "\u200c\u200d")


def _letter_name(token: str) -> bool:
    return (len(token) == 1 and token.isascii() and token.isalpha()) or token in _LETTER_NAMES()


def spelled_out(reply: str) -> str | None:
    """The run of `SPELLED_MIN_LETTERS` or more letter names in `reply` ("ఆర్ వై టీ యు ...",
    "r y t u"), or None."""
    run: list[str] = []
    best: list[str] = []
    for token in _TOKEN_BREAK.split(reply.translate(_JOINERS)):
        if token and _letter_name(token):
            run.append(token)
            if len(run) > len(best):
                best = list(run)
        elif token:
            run = []
    return " ".join(best) if len(best) >= SPELLED_MIN_LETTERS else None


def asked_answered(reply: str, previous_reply: str) -> str | None:
    """The question of `reply` that asks a question of `previous_reply` again with more in
    it (an option added, a clause around it), or None. Word for word is `asked_again`'s."""
    before = [s for s in sentences(previous_reply) if is_question(s)]
    return next(
        (
            q
            for q in sentences(reply)
            if is_question(q)
            for b in before
            if _same_question(q, b) and not same_reply(q, b) and len(_content(q)) > len(_content(b))
        ),
        None,
    )


#: Share of a sentence's meaningful words the previous reply already said, for `restated`.
RESTATED_SHARE: Final = 0.75
#: Meaningful words a sentence needs before `restated` judges it: a short courtesy is not a
#: point made twice.
RESTATED_MIN_WORDS: Final = 4


def restated(reply: str, previous_reply: str) -> str | None:
    """The statement of `reply` that a statement of `previous_reply` already made in nearly
    the same words, or None. Questions are `asked_again`'s and `asked_answered`'s, and a
    sentence said again word for word is `said_again`'s."""
    statements = [s for s in sentences(previous_reply) if not is_question(s)]
    before = [_content(s) for s in statements]
    for sentence in sentences(reply):
        words = _content(sentence)
        if is_question(sentence) or len(words) < RESTATED_MIN_WORDS:
            continue
        if any(same_reply(sentence, earlier) for earlier in statements):
            continue
        if any(
            len(words & b) / min(len(words), len(b)) >= RESTATED_SHARE
            for b in before
            if len(b) >= RESTATED_MIN_WORDS
        ):
            return sentence
    return None


#: A label in straight single quotes, as a model writes one ('Tap here to install'); not an
#: apostrophe, which has a letter on one side.
_SINGLE_QUOTED: Final = re.compile(r"(?<!\w)'([^'\n]{1,40})'(?!\w)")


def invented_label(reply: str, given: str) -> str | None:
    """A label `reply` quotes as on the screen (`script_lint.screen_labels`, or in straight
    single quotes) that `given` (the agent's script and facts, and what the caller said) does
    not hold, or None."""
    held = given.casefold()
    labels = (*screen_labels(reply), *(m.group(1).strip() for m in _SINGLE_QUOTED.finditer(reply)))
    return next((label for label in labels if label and label.casefold() not in held), None)


def asked_again(reply: str, previous_reply: str) -> str | None:
    """The question of `reply` that repeats one of `previous_reply` word for word, or None."""
    before = [s for s in sentences(previous_reply) if is_question(s)]
    return next(
        (q for q in sentences(reply) if is_question(q) and any(same_reply(q, b) for b in before)),
        None,
    )


#: A caller saying they have done something themselves, on their own screen: "done", "it's
#: saved", "అయింది", "సేవ్ చేశాను", "हो गया" (D-906). The agent's "saved, good" after that
#: acknowledges the caller's act, which `ACTION_CLAIM_RULE` allows ("or they say they did").
_CALLER_DONE: Final = _LivePattern(lambda: _say("turn_checks._CALLER_DONE"), re.IGNORECASE)
#: What turns a caller's "done" into its opposite: "not done", "కాలేదు", "नहीं हुआ".
_CALLER_NOT: Final = _LivePattern(lambda: _say("turn_checks._CALLER_NOT"), re.IGNORECASE)


def caller_says_done(said: str) -> bool:
    """Does this caller line report something they did themselves? A question or a negative
    never does, one with no "?" included ("ఏమయ్యాక చెప్పాలి", after what?). English is read by
    its "?" only, so the caller's "Did it." stays a done."""
    return (
        bool(_CALLER_DONE.search(said)) and not _asks_by_word(said) and not _CALLER_NOT.search(said)
    )


def claims_done(text: str, *, caller_said: str = "") -> bool:
    """Does this agent line say something was done (placed, saved, booked, sent)? Not when it
    follows the caller saying they did it (`caller_says_done`): that acknowledges their act."""
    return bool(_CLAIMS_DONE.search(text)) and not caller_says_done(caller_said)


# --- an action and "is it done?" in one turn (Telugu campaign call of 24 Nov 2026, 12:15) -----
#
# Six steps of that call ended "... log in. Have you logged in?": the person had no time to
# do it, and a turn ending on a question also starts the engine's re-ask timer, so a silence
# spent tapping is answered with the question again. Read by structure, so it is the same
# rule in every language: a clause that gives an action, then a last yes/no question asking
# whether it is done or shows. What each language can be read for:
# - English: the instruction by its verb (`script_lint.tells_caller_to_act`) and the
#   question by its words (`_EN_ASKS_DONE`), both in code.
# - Telugu: the question by the founder's lists alone: one of the done-words a caller
#   answers with (`_CALLER_DONE`) asked with a yes/no ending (`_TE_YES_NO_ENDINGS`) in place
#   of its last letters, or a short yes/no question naming a word of the instruction before
#   it. The instruction is not read by its words (no list of Telugu instruction forms
#   exists), so any statement before such a question counts, and a question about something
#   else ("Android or iPhone?", a question word, a choice) never does.
# - Hindi: a done-word from the same list said in the question ("ho gaya?").
# - Any other language: only an English action or done-word written in it.

#: The English of asking whether an action is done or its result shows: "Did it open?",
#: "Have you logged in?", "Can you see it?". "Do you have Chrome?" asks about the phone.
_EN_ASKS_DONE: Final = re.compile(
    r"^(?:did|has|have|is|are|was|were|does|do|can|could)\b.*\b(?:opens?|opened|done|"
    r"finished|worked|works|installed|logged|signed|loaded|loads|appear(?:s|ed)?|come|came|"
    r"showing|shows|see|there|added|saved|selected|chosen|chose|typed|entered|downloaded|"
    r"tapped|clicked|pressed|ready)\b",
    re.IGNORECASE,
)
#: Regular-expression syntax: an alternative of `_CALLER_DONE` with none is a plain word.
_REGEX_SYNTAX: Final = re.compile(r"[\\()\[\]{}?*+.^$|\s]")
#: The founder's done-words that are plain words, read from the same entry as
#: `caller_says_done`, so the two can never disagree about what "done" is.
_DONE_WORDS: Final = _Live(
    lambda: tuple(
        word
        for word in _say("turn_checks._CALLER_DONE").split("|")
        if word and not _REGEX_SYNTAX.search(word)
    )
)
#: Characters two words share at their start to name one thing ("login" and "logged").
_STEM_CHARS: Final = 5
#: Meaningful words a question may have to be only the check on the step before it.
DONE_CHECK_MAX_WORDS: Final = 4


def _last_word(question: str) -> str:
    """The question's last word that is not a filler or a polite particle."""
    meaningful = [w for w in _words(question) if w not in _FILLER()]
    return meaningful[-1] if meaningful else ""


def _yes_no_ending(word: str) -> str | None:
    return next((e for e in _TE_YES_NO_ENDINGS() if word.endswith(e) and len(word) > len(e)), None)


def _asks_if_done(question: str) -> bool:
    """A question whether something is done or shows, in the ways the docs above list."""
    if _EN_ASKS_DONE.search(" ".join(_words(question))):
        return True
    if _CALLER_DONE.search(question) and not _CALLER_NOT.search(question):
        return True
    word = _last_word(question)
    ending = _yes_no_ending(word)
    if ending is None:
        return False
    stem = word[: -len(ending)]
    return any(done.startswith(stem) for done in _DONE_WORDS())


def _names_the_step(question: str, instruction: str) -> bool:
    """A short yes/no question that names a word of the instruction before it ("log in ...
    logged in?"): it can only be asking whether that instruction is done."""
    asked = {w for w in _content(question) if len(w) >= _STEM_CHARS}
    if not asked or len(_content(question)) > DONE_CHECK_MAX_WORDS:
        return False
    if _yes_no_ending(_last_word(question)) is None and not _EN_QUESTION.search(question):
        return False
    told = {w[:_STEM_CHARS] for w in _content(instruction) if len(w) >= _STEM_CHARS}
    return any(w[:_STEM_CHARS] in told for w in asked)


def _gives_action(clause: str) -> bool:
    if is_question(clause):
        return False
    return has_indic_letters(clause) or tells_caller_to_act(clause)


def asks_done_too_soon(reply: str) -> str | None:
    """The question, when a reply gives the caller something to do and then asks in the same
    turn whether it is done; None otherwise. "Tap the menu. Tell me when it opens." asks
    nothing and is not this; it is `asks_when_done`'s."""
    parts = sentences(reply)
    if not parts or not is_question(parts[-1]):
        return None
    pieces = [p.strip() for p in _CLAUSE_MARK.split(parts[-1]) if p.strip()]
    question, before = pieces[-1], [*parts[:-1], *pieces[:-1]]
    if not before or len(_OR.split(question)) > 1 or _EITHER.search(question):
        return None
    if _asks_wh(_HI_QUESTION.sub(" ", " ".join(_words(question)))):
        return None
    if not any(_gives_action(clause) for clause in before):
        return None
    if _asks_if_done(question) or _names_the_step(question, before[-1]):
        return question
    return None


#: The agent saying it already told the caller something: "as I said", "చెప్పాను కదా",
#: "ముందే చెప్పాను", "मैंने बताया था". The caller's own "మీరు చెప్పినట్టు" (as you said) is not one.
_SAID_BEFORE: Final = _LivePattern(lambda: _say("turn_checks._SAID_BEFORE"), re.IGNORECASE)
_PRICE_WORD: Final = _LivePattern(lambda: _say("turn_checks._PRICE_WORD"), re.IGNORECASE)


def claims_said_before(text: str) -> bool:
    """Does this agent line say it already told the caller something?"""
    return bool(_SAID_BEFORE.search(text))


def _fact_words(sentence: str) -> set[str]:
    """The words of a sentence that carry a fact a caller could be wrong-footed by: digits,
    number words and price words."""
    numbers = re.compile(f"(?:{_EN_NUMBER}|{_TE_NUMBER()}|{_HI_NUMBER()})", re.IGNORECASE)
    return {
        w
        for w in _words(sentence)
        if any(ch.isdigit() for ch in w) or numbers.fullmatch(w) or _PRICE_WORD.fullmatch(w)
    }


def false_recall(reply: str, said_before: str) -> str | None:
    """The sentence of `reply` that claims it already said a figure no earlier reply said, or
    None. Only figures count (a number or a price), so "as I said, we deliver" about a line
    in the greeting, which a test conversation does not show, is left alone."""
    earlier = set(_words(said_before))
    for sentence in sentences(reply):
        if claims_said_before(sentence) and _fact_words(sentence) - earlier:
            return sentence
    return None


def _asks_for_number(reply: str) -> bool:
    return any(
        _PHONE_NUMBER.search(s) and _ASKS_FOR.search(s) and not _SAME_NUMBER.search(s)
        for s in sentences(reply)
    )


def _digit_count(text: str) -> int:
    """Digits a caller line gives towards a phone number. Fewer than three is a quantity or
    a time ("2 kg"), not part of a number."""
    digit_words = _DIGIT_WORDS()
    count = sum(ch.isdigit() for ch in text) + sum(w in digit_words for w in _words(text))
    return count if count >= 3 else 0


def same_reply(a: str, b: str) -> bool:
    left, right = _words(a), _words(b)
    if not left or not right:
        return False
    if left == right:
        return True
    shared = len(set(left) & set(right)) / max(len(set(left)), len(set(right)))
    return shared >= 0.9 and abs(len(left) - len(right)) <= max(2, len(left) // 10)


#: Where a reply's opening reaction ends: its first comma, full stop or other mark.
#: The full-width comma and question mark are written as escapes (RUF001).
_OPENER_END: Final = re.compile("[,.!?;:\\u0964\\uff0c\\uff1f]")
#: Replies one reaction may open before it reads as stock (D-894): on the founder's calls of
#: 27 Oct 2026 "మంచిది అండి" or "సరే అండి" came before every next question. Three, not two,
#: because the same "హా" twice in a call is ordinary speech.
STOCK_OPENER_REPLIES: Final = 3


def opener(reply: str) -> str | None:
    """The short lead a reply opens with ("సరే అండి" of "సరే అండి, ఏ ఏరియా?"), lower case,
    or None when the reply leads with content: the script checks' own rule
    (`script_lint.line_opener`), so a script line and a reply are read alike."""
    return line_opener(reply)


def reaction_lead(line: str) -> str | None:
    """The reaction a written line opens with before going on to say something ("very good"
    of "Very good. Now open the app."), lower case, or None.

    For the script writer, not for live replies: on a call a reaction can rightly answer a
    yes/no question, but a script line cannot see what it answers, and the in-call model
    copies a step's line into every reply (the Varsha calls of 20-21 Nov 2026 opened nearly
    every turn with one). A line that is only a reaction is `only_reaction`'s; a head that
    is only an honorific ("Sir, ...") is an address, and a line that says goodbye is a close,
    where thanks before the goodbye is the turn."""
    flat = " ".join(line.replace(chr(0x2019), "'").split())
    parts = _OPENER_END.split(flat, maxsplit=1)
    if len(parts) < 2:
        return None
    head, rest = _words(parts[0]), _words(parts[1])
    if not head or not rest or _GOODBYE.search(line):
        return None
    reaction = _ACKNOWLEDGEMENT()
    if reaction.fullmatch(" ".join(head)) is None or reaction.fullmatch(" ".join(rest)):
        return None
    if honorific_count(parts[0]) == len(head):
        return None
    return " ".join(head)


def without_reaction(line: str) -> str:
    """`line` from its own point on, without the reaction it opens with (`reaction_lead`), for
    a line Pip writes: the founder's rule is that a line starts with its point, never a
    reaction, and a model asked to drop one in a repair round kept it (the first step of a
    Telugu draft of 29 Nov 2026 still opened "no problem andi" after its rounds). A line with
    no such reaction comes back unchanged."""
    if reaction_lead(line) is None:
        return line
    flat = " ".join(line.replace(chr(0x2019), "'").split())
    rest = _OPENER_END.split(flat, maxsplit=1)[1].strip()
    if not rest:
        return line
    return rest[0].upper() + rest[1:] if rest[0].isascii() else rest


#: The words at a reply's end that count as its closing tag. Three, not the two a script's
#: lines are held to: a spoken Telugu question often ends on the same yes/no verb and the
#: polite tag ("... ఉందా అండి?"), which is how the language asks, not a habit.
REPLY_ENDING_WORDS: Final = 3


def _stock_closer(replies: Sequence[str]) -> tuple[str, int] | None:
    """The ending (`script_lint.line_ending`) shared by `STOCK_OPENER_REPLIES` or more of
    `replies`, with its count. A goodbye is left out: closing a call alike is not a habit. A
    reply said again word for word counts once, as it is `said_again`'s."""
    counts: dict[str, int] = {}
    for reply in dict.fromkeys(" ".join(r.split()) for r in replies):
        said = None if _GOODBYE.search(reply) else line_ending(reply, REPLY_ENDING_WORDS)
        if said is not None:
            counts[said] = counts.get(said, 0) + 1
    return next(((said, n) for said, n in counts.items() if n >= STOCK_OPENER_REPLIES), None)


def _stock_opener(replies: Sequence[str]) -> tuple[str, int] | None:
    """The first reaction that opens `STOCK_OPENER_REPLIES` or more of `replies`, with its
    count; else, when that many replies in a row open with SOME reaction before their point
    (`reaction_lead`), those reactions joined, with their count. In a row, because "Sure,"
    then "Got it," while taking a number is how anyone talks, and a reply between them that
    leads with its point breaks the habit. On the
    26 Nov 2026 call the reactions rotated ("సరే అండి", "చాలా మంచిది అండి", "చాలా సంతోషం
    అండి"), so no one of them reached three while every reply still opened with one."""
    counts: dict[str, int] = {}
    for reply in replies:
        said = opener(reply)
        if said is not None:
            counts[said] = counts.get(said, 0) + 1
    same = next(((said, n) for said, n in counts.items() if n >= STOCK_OPENER_REPLIES), None)
    if same is not None:
        return same
    run: list[str] = []
    for reply in replies:
        said = reaction_lead(reply)
        run = [*run, said] if said is not None else []
        if len(run) >= STOCK_OPENER_REPLIES:
            return " / ".join(dict.fromkeys(run)), len(run)
    return None


#: Where a caller could have found the business, each by the spellings a reply uses. Only
#: places that are not this call: WhatsApp is left out because an agent may rightly offer it.
_CHANNELS: Final[_Live[tuple[re.Pattern[str], ...]]] = _Live(
    lambda: tuple(
        re.compile(pattern, re.IGNORECASE) for pattern in _word_list("turn_checks._CHANNELS")
    )
)
#: The caller as the subject: "you", "మీరు", "आपने".
_YOU: Final = _LivePattern(lambda: _say("turn_checks._YOU"), re.IGNORECASE)


def _invented_source(reply: str, known: str) -> str | None:
    """The sentence of `reply` that tells the caller about a website or listing ("you
    enquired on our website", "see the flats on our website") when nothing in `known` (what
    the caller said, the agent's facts and script) names it, or None. A question ("did you
    see us on Google?") asks rather than tells, so it is left alone."""
    for sentence in sentences(reply):
        if is_question(sentence) or not _YOU.search(sentence):
            continue
        for channel in _CHANNELS():
            if channel.search(sentence) and not channel.search(known):
                return sentence
    return None


#: The agent telling the caller about contact before this call: an enquiry they made, a
#: previous call or conversation, "last time". Detection words, not speech (D-915).
_CLAIMS_HISTORY: Final = _LivePattern(lambda: _say("turn_checks._CLAIMS_HISTORY"), re.IGNORECASE)
#: "Earlier you asked": on a call where the caller has asked something, that may be this
#: call, so it counts only before the caller has asked anything.
_ASKED_EARLIER: Final = _LivePattern(lambda: _say("turn_checks._ASKED_EARLIER"), re.IGNORECASE)
#: A sentence that asks about contact before rather than claiming it ("did you enquire?").
_ASKS_ABOUT_IT: Final = _LivePattern(lambda: _say("turn_checks._ASKS_ABOUT_IT"), re.IGNORECASE)
#: An enquiry named in the agent's script or facts: the owner may be saying its callers did
#: enquire, so a claim of it is the owner's word rather than invented.
_ENQUIRY_WORDS: Final = _LivePattern(lambda: _say("turn_checks._ENQUIRY_WORDS"), re.IGNORECASE)
#: Words in the caller's own lines that say there was contact before ("I called last week",
#: "I already enquired"). Broader than the script's, because a caller line is short and
#: about this person, and a false mistake costs more than a missed one.
_CALLER_HISTORY: Final = _LivePattern(lambda: _say("turn_checks._CALLER_HISTORY"), re.IGNORECASE)


#: Share of a presumed line's words a reply must say for it to be that line said. The in-call
#: model copies a step's line close to word for word (the 9 Nov 2026 call said it exactly),
#: so most of its words, not all, are what is looked for.
PRESUMED_LINE_SHARE: Final = 0.7
#: Words a line needs before it can be recognised in a reply at all.
PRESUMED_LINE_MIN_WORDS: Final = 4


def said_presumed_line(reply: str, lines: Sequence[str]) -> str | None:
    """The line of `lines` that `reply` says, or None. `lines` are the script's own lines for
    steps it reaches with callers they do not fit (`script_lint.presumed_lines`), so the check
    reads words the owner wrote and needs no word list in any language."""
    said = set(_words(reply))
    for line in lines:
        words = set(_words(line))
        if len(words) >= PRESUMED_LINE_MIN_WORDS and (
            len(words & said) / len(words) >= PRESUMED_LINE_SHARE
        ):
            return line
    return None


def false_history(reply: str, *, caller_asked: bool) -> str | None:
    """The sentence of `reply` that tells the caller about an enquiry, call or conversation
    before this one, or None. `caller_asked`: the caller has asked something on this call,
    so "earlier you asked" may mean this call and is left alone."""
    for sentence in sentences(reply):
        if _ASKS_ABOUT_IT.search(sentence):
            continue
        if _CLAIMS_HISTORY.search(sentence) or (
            not caller_asked and _ASKED_EARLIER.search(sentence)
        ):
            return sentence
    return None


# --- D-945: who-then-ask, a known name asked again, promises, weekdays --------------------

#: The caller asking who is calling or why.
_ASKS_WHO: Final = _LivePattern(lambda: _say("turn_checks._ASKS_WHO"), re.IGNORECASE)
#: The caller giving their own name.
_GIVES_NAME: Final = _LivePattern(lambda: _say("turn_checks._GIVES_NAME"), re.IGNORECASE)
#: The agent asking for the caller's name.
_ASKS_NAME: Final = _LivePattern(lambda: _say("turn_checks._ASKS_NAME"), re.IGNORECASE)


def asks_name(text: str) -> bool:
    """Whether a line asks for the person's name."""
    return bool(_ASKS_NAME.search(text))


def _stacked_after_who(caller_said: str, reply: str) -> str | None:
    """The question a reply to "who is this?" asked after answering it (D-945), or None."""
    if not _ASKS_WHO.search(caller_said):
        return None
    parts = sentences(reply)
    if all(is_question(s) for s in parts):
        return None
    return next((s for s in parts if is_question(s)), None)


_WEEKDAYS: Final[_Live[tuple[tuple[str, ...], ...]]] = _Live(
    lambda: (
        _word_list("turn_checks._WEEKDAYS.1"),
        _word_list("turn_checks._WEEKDAYS.2"),
        _word_list("turn_checks._WEEKDAYS.3"),
        _word_list("turn_checks._WEEKDAYS.4"),
        _word_list("turn_checks._WEEKDAYS.5"),
        _word_list("turn_checks._WEEKDAYS.6"),
        _word_list("turn_checks._WEEKDAYS.7"),
    )
)
_MONTHS: Final[_Live[tuple[tuple[str, ...], ...]]] = _Live(
    lambda: (
        _word_list("turn_checks._MONTHS.1"),
        _word_list("turn_checks._MONTHS.2"),
        _word_list("turn_checks._MONTHS.3"),
        _word_list("turn_checks._MONTHS.4"),
        _word_list("turn_checks._MONTHS.5"),
        _word_list("turn_checks._MONTHS.6"),
        _word_list("turn_checks._MONTHS.7"),
        _word_list("turn_checks._MONTHS.8"),
        _word_list("turn_checks._MONTHS.9"),
        _word_list("turn_checks._MONTHS.10"),
        _word_list("turn_checks._MONTHS.11"),
        _word_list("turn_checks._MONTHS.12"),
    )
)


def _alternation(groups: tuple[tuple[str, ...], ...]) -> str:
    names = sorted({name for group in groups for name in group}, key=len, reverse=True)
    return "|".join(re.escape(name) for name in names)


def _weekday_word() -> str:
    return rf"(?<![A-Za-z])({_alternation(_WEEKDAYS())})(?![A-Za-z])"


def _month_word() -> str:
    return rf"(?<![A-Za-z])({_alternation(_MONTHS())})(?![A-Za-z.])"


def _day_number() -> str:
    return _say("turn_checks._DAY_NUMBER")


def _tomorrow() -> str:
    return _say("turn_checks._TOMORROW")


_WEEKDAY_THEN_DATE: Final = _LivePattern(
    lambda: rf"{_weekday_word()}[,\s]+(?:the\s+)?{_day_number()}\s*{_month_word()}",
    re.IGNORECASE,
)
_DATE_THEN_WEEKDAY: Final = _LivePattern(
    lambda: rf"{_day_number()}\s*{_month_word()}[,\s]+{_weekday_word()}", re.IGNORECASE
)
_TOMORROW_WEEKDAY: Final = _LivePattern(
    lambda: (
        rf"(?<![A-Za-z])(tomorrow|{_tomorrow()})[,\s]+{_weekday_word()}"
        rf"|{_weekday_word()}[,\s]+(tomorrow|{_tomorrow()})"
    ),
    re.IGNORECASE,
)


def _index_of(word: str, groups: tuple[tuple[str, ...], ...]) -> int:
    folded = word.casefold()
    return next(i for i, group in enumerate(groups) if folded in group)


def _date_near(today: date, month: int, day: int) -> date | None:
    """The first `day` of `month` no more than a month before `today`: a date said on a call
    is at most a few weeks back and otherwise ahead. None for a day that month lacks.

    A year that lacks the day is skipped, not taken as the answer: 29 February is missing
    from last year when this one is a leap year."""
    for year in (today.year - 1, today.year, today.year + 1):
        try:
            found = date(year, month, day)
        except ValueError:
            continue
        if found >= today - timedelta(days=31):
            return found
    return None


def wrong_weekday(reply: str, today: date) -> str | None:
    """A weekday said with a date (or with "tomorrow") it does not fall on in the IST
    calendar, quoted, or None (D-945). Only digit dates and named months and weekdays are
    read: a date said in number words is left to the judge."""
    for match in _WEEKDAY_THEN_DATE.finditer(reply):
        weekday, day, month = match.group(1), int(match.group(2)), match.group(3)
        found = _date_near(today, _index_of(month, _MONTHS()) + 1, day)
        if found is not None and found.weekday() != _index_of(weekday, _WEEKDAYS()):
            return match.group(0)
    for match in _DATE_THEN_WEEKDAY.finditer(reply):
        day, month, weekday = int(match.group(1)), match.group(2), match.group(3)
        found = _date_near(today, _index_of(month, _MONTHS()) + 1, day)
        if found is not None and found.weekday() != _index_of(weekday, _WEEKDAYS()):
            return match.group(0)
    tomorrow = (today + timedelta(days=1)).weekday()
    for match in _TOMORROW_WEEKDAY.finditer(reply):
        weekday = match.group(2) or match.group(3)
        if _index_of(weekday, _WEEKDAYS()) != tomorrow:
            return match.group(0)
    return None


# --- The Rytu Khata campaign call of 29 Nov 2026 (08:25) -----------------------------------
#
# A guided set-up call whose page named only how the turns sounded. What it missed: an open
# "why not yet?" followed by the agent's own guess at the answer; a button placed at the top
# of the screen and then at the bottom, neither of which its steps said; "next" taken as the
# page being open; the caller asking for the app in English and the agent carrying on; a
# call-back hour the agent chose when the caller said only "in two days"; and thanks said
# three times in the last reply.

#: Words a question shares with the open question before it, at least, for it to be a guess
#: at that question's answer rather than a second question.
GUESS_SHARED_WORDS: Final = 2
#: Letters two words share from their start to count as one word in two forms
#: ("started" / "start", a Telugu verb with a statement and a question ending).
_SAME_STEM: Final = 4


def _same_stem(a: str, b: str) -> bool:
    return a == b or (min(len(a), len(b)) >= _SAME_STEM and a[:_SAME_STEM] == b[:_SAME_STEM])


def suggested_answer(parts: Sequence[str]) -> str | None:
    """The question that guesses the answer to the open question before it ("why have you
    not started? was it hard to start?"), quoted from `parts` (a reply's sentences), or None.
    A guess is a yes/no question that repeats most of what the open one asked and adds the
    answer; a question offering choices or restating the first in plainer words is not."""
    questions = [s for s in parts if is_question(s)]
    for asked, guess in pairwise(questions):
        if (
            not _asks_wh(asked)
            or _asks_wh(guess)
            or _restates(guess)
            or _EITHER.search(guess)
            or _ASKS_TO_TELL.search(guess)
        ):
            continue
        before, after = _content(asked), _content(guess)
        shared = {w for w in after if any(_same_stem(w, v) for v in before)}
        if len(shared) >= GUESS_SHARED_WORDS and after - shared:
            return guess
    return None


# Where something is on the screen. English is in code and every listed form is a phrase
# ("at the top", "top right"), never a bare "left" or "right", which also mean "remaining"
# and "correct" ("on the right track", "to the right person").
_NOT_A_SIDE: Final = (
    r"(?!\s+(?:time|one|answer|option|place|person|people|thing|track|way|number|plan|page))"
)
_PLACES: Final[dict[str, _LivePattern]] = {
    "top": _LivePattern(
        lambda: _extend(
            r"\b(?:at|on|in|near) the top\b|\btop (?:of|right|left|corner|bar)\b|\bupper\b",
            "turn_checks._PLACE_TOP",
        ),
        re.IGNORECASE,
    ),
    "bottom": _LivePattern(
        lambda: _extend(
            r"\b(?:at|on|in|near) the bottom\b|\bbottom (?:of|right|left|corner|bar)\b|"
            r"\blower (?:part|half|side|corner)\b",
            "turn_checks._PLACE_BOTTOM",
        ),
        re.IGNORECASE,
    ),
    "left": _LivePattern(
        lambda: _extend(
            rf"\b(?:on|to) the left\b{_NOT_A_SIDE}|\bleft[- ](?:side|corner|hand)\b|"
            r"\b(?:top|bottom|upper|lower)[- ]left\b",
            "turn_checks._PLACE_LEFT",
        ),
        re.IGNORECASE,
    ),
    "right": _LivePattern(
        lambda: _extend(
            rf"\b(?:on|to) the right\b{_NOT_A_SIDE}|\bright[- ](?:side|corner|hand)\b|"
            r"\b(?:top|bottom|upper|lower)[- ]right\b",
            "turn_checks._PLACE_RIGHT",
        ),
        re.IGNORECASE,
    ),
}
_OPPOSITE: Final = {"top": "bottom", "bottom": "top", "left": "right", "right": "left"}
_ASKS_WHERE: Final = _LivePattern(
    lambda: _extend(r"\bwhere\b", "turn_checks._ASKS_WHERE"), re.IGNORECASE
)
_CANT_SEE: Final = _LivePattern(
    lambda: _extend(r"\b(?:can'?t|cannot|don'?t) (?:see|find)\b", "turn_checks._CANT_SEE"),
    re.IGNORECASE,
)


def screen_places(sentence: str) -> frozenset[str]:
    """The sides of the screen `sentence` puts something on: "top", "bottom", "left",
    "right"."""
    return frozenset(side for side, pattern in _PLACES.items() if pattern.search(sentence))


# A word's consonant sounds, so a name the agent says in the call's letters ("plus" written
# in Telugu) is matched with the same name in the English of its steps. Every Indic Unicode
# block keeps ISCII's layout, so one table of offsets serves Telugu, Devanagari and the rest.
# Sounds an Indian speaker merges in a borrowed word share a letter (c/k, j/g/z, t/d, w/v,
# the s sounds), vowels, h and y are dropped, and an r before a consonant or at the end is
# dropped, as it is not said ("farm"). We do not have a transliteration table, and a
# romaniser library would add a dependency for this one comparison; the consonant skeleton is
# enough to tell button names apart, which is all it is used for.
_INDIC_SOUNDS: Final[dict[int, str]] = {
    0x02: "n",
    **dict.fromkeys((0x15, 0x16, 0x1A, 0x1B, 0x58, 0x59), "k"),
    **dict.fromkeys((0x17, 0x18, 0x1C, 0x1D, 0x5A, 0x5B), "g"),
    **dict.fromkeys((0x19, 0x1E, 0x23, 0x28), "n"),
    **dict.fromkeys((0x1F, 0x20, 0x21, 0x22, 0x24, 0x25, 0x26, 0x27, 0x5C, 0x5D), "t"),
    0x2A: "p",
    **dict.fromkeys((0x2B, 0x5E), "f"),
    **dict.fromkeys((0x2C, 0x2D), "b"),
    0x2E: "m",
    **dict.fromkeys((0x2F, 0x5F), "y"),
    **dict.fromkeys((0x30, 0x31), "r"),
    **dict.fromkeys((0x32, 0x33, 0x34), "l"),
    0x35: "v",
    **dict.fromkeys((0x36, 0x37, 0x38), "s"),
    0x39: "h",
}
_INDIC_FIRST: Final = 0x0900
_INDIC_LAST: Final = 0x0D7F
_VIRAMA: Final = 0x4D
_NUKTA: Final = 0x3C
#: Offsets of the vowel letters and the vowel signs in an Indic block.
_INDIC_VOWEL_LETTERS: Final = range(0x05, 0x15)
_INDIC_VOWEL_SIGNS: Final = range(0x3E, 0x4D)
_LATIN_SOUNDS: Final = (
    ("ph", "f"),
    ("sh", "s"),
    ("ch", "k"),
    ("th", "t"),
    ("ck", "k"),
    ("qu", "kv"),
    ("x", "ks"),
)
_SOFT_C: Final = re.compile(r"c(?=[eiy])")
_LATIN_MERGE: Final = str.maketrans({"c": "k", "q": "k", "j": "g", "z": "g", "w": "v", "d": "t"})
_VOWEL: Final = "a"
#: The shortest skeleton two names are compared by: two consonants match too much.
SOUND_KEY_MIN: Final = 3


def _indic_sounds(word: str) -> list[str]:
    out: list[str] = []
    points = [ord(ch) for ch in word]
    for i, point in enumerate(points):
        if not _INDIC_FIRST <= point <= _INDIC_LAST:
            continue
        offset = point & 0x7F
        if offset in _INDIC_VOWEL_LETTERS or offset in _INDIC_VOWEL_SIGNS:
            out.append(_VOWEL)
            continue
        sound = _INDIC_SOUNDS.get(offset)
        if sound is None:
            continue
        out.append(sound)
        if sound == "n" and offset == 0x02:
            continue
        rest = [
            p & 0x7F
            for p in points[i + 1 :]
            if _INDIC_FIRST <= p <= _INDIC_LAST and p & 0x7F != _NUKTA
        ]
        # A consonant with neither a virama nor a vowel sign after it carries the inherent
        # vowel, except at the end of the word.
        if rest and rest[0] != _VIRAMA and rest[0] not in _INDIC_VOWEL_SIGNS:
            out.append(_VOWEL)
    return out


def _latin_sounds(word: str) -> list[str]:
    text = word.lower()
    for spelling, sound in _LATIN_SOUNDS:
        text = text.replace(spelling, sound)
    text = _SOFT_C.sub("s", text).translate(_LATIN_MERGE)
    return [_VOWEL if ch in "aeiouy" else ch for ch in text if ch.isalpha()]


def sound_key(word: str) -> str:
    """The consonant skeleton two spellings of one name share ("plus" in English letters and
    in Telugu ones both give "pls")."""
    sounds = _indic_sounds(word) if has_indic_letters(word) else _latin_sounds(word)
    kept = [
        s
        for i, s in enumerate(sounds)
        if s != "r" or (i + 1 < len(sounds) and sounds[i + 1] == _VOWEL)
    ]
    key = "".join(s for s in kept if s not in (_VOWEL, "h", "y"))
    return re.sub(r"(.)\1+", r"\1", key)


def sounds_alike(a: str, b: str) -> bool:
    """Whether two skeletons (`sound_key`) name one thing: the shorter, of at least
    `SOUND_KEY_MIN` sounds, starts the longer, so a Telugu ending ("in Telugu") still
    matches."""
    short, long = sorted((a, b), key=len)
    return len(short) >= SOUND_KEY_MIN and long.startswith(short)


#: English words of a screen or a step that name no one thing on it: "the button at the top"
#: says nothing about which button.
_GENERIC_NAMES: Final = frozenset(
    {
        "screen", "button", "buttons", "icon", "option", "options", "app", "apps", "tap",
        "click", "press", "open", "type", "home", "page", "menu", "bar", "symbol", "sign",
        "phone", "top", "bottom", "left", "right", "side", "corner", "there", "here",
        "then", "now", "the", "and", "see", "find", "look", "will", "this", "that", "with",
        "your", "you", "them", "they", "their", "tell", "ask", "say", "when", "what", "where",
        "which", "once", "show", "shows", "list", "enter", "choose", "select", "next", "back",
        "done", "check", "website", "browser", "link", "address",
    }
)  # fmt: skip
_GENERIC_KEYS: Final = frozenset(sound_key(w) for w in _GENERIC_NAMES)
_LATIN_NAME: Final = re.compile(r"[A-Za-z]{2,}")
#: Straight and curly quotes, spelled as code points so no look-alike sits in the source.
_QUOTE_MARKS: Final = "\"'" + "".join(map(chr, (0x2018, 0x2019, 0x201C, 0x201D)))
_QUOTED_NAME: Final = re.compile(f"[{_QUOTE_MARKS}]([^{_QUOTE_MARKS}]{{1,40}})[{_QUOTE_MARKS}]")


def _name_key(word: str) -> str | None:
    key = sound_key(word)
    if len(key) < SOUND_KEY_MIN or any(sounds_alike(key, g) for g in _GENERIC_KEYS):
        return None
    return key


def _native_words(text: str) -> list[str]:
    """The words of `text` in an Indian script that could name something: a word telling the
    caller to act ("press", "do") is left out, because its skeleton meets English names by
    chance ("do" in Telugu and "kind" share one)."""
    endings, generic = _VERB_ENDINGS(), _GENERIC_NATIVE()
    return [
        w
        for w in _words(text)
        if has_indic_letters(w)
        and not names_caller_action(w)
        and not w.endswith(endings)
        and not w.startswith(generic)
    ]


#: Endings of a verb in the call languages ("do", "it shows", "I did"): a word ending so is
#: an action or a statement, never the name of a button.
_VERB_ENDINGS: Final = _Live(lambda: _word_list("turn_checks._VERB_ENDINGS"))
#: The call languages' words for a button, an option, an icon or the screen, which name no
#: one thing on it (`_GENERIC_NAMES` in English), matched at the start of a word.
_GENERIC_NATIVE: Final = _Live(lambda: _word_list("turn_checks._GENERIC_NATIVE"))


def _word_keys(text: str) -> set[str]:
    """The name skeletons of every word of `text`, in any script, generic words left out."""
    pieces = [*_LATIN_NAME.findall(text), *_native_words(text)]
    return {key for piece in pieces if (key := _name_key(piece)) is not None}


def _named_things(sentence: str, known_keys: frozenset[str]) -> set[str]:
    """What `sentence` names: its English words, and those of its other words that sound
    like a name the agent's steps or facts use (`known_keys`). The words of the place itself
    ("below" in "the bottom of the screen") name nothing."""
    place_words = {
        w
        for pattern in _PLACES.values()
        for found in pattern.finditer(sentence)
        for w in _words(found.group(0))
    }
    latin = {key for w in _LATIN_NAME.findall(sentence) if (key := _name_key(w)) is not None}
    native = {
        key
        for w in _native_words(sentence)
        if w not in place_words
        and (key := _name_key(w)) is not None
        and any(sounds_alike(key, k) for k in known_keys)
    }
    return latin | native


def _share(a: set[str], b: set[str] | frozenset[str]) -> bool:
    return any(sounds_alike(x, y) for x in a for y in b)


@dataclass(frozen=True, slots=True)
class _Placed:
    sides: frozenset[str]
    things: frozenset[str]
    said: str


def _placed_lines(known: str) -> list[_Placed]:
    return [
        _Placed(sides, frozenset(_word_keys(s)), s)
        for s in sentences(known)
        if (sides := screen_places(s))
    ]


def _backed_place(
    sides: frozenset[str], things: set[str], placed: Sequence[_Placed], known_keys: frozenset[str]
) -> bool:
    """Whether the agent's steps or facts could have given this place: some line of them puts
    something on exactly these sides, and, when the sentence names a thing those steps also
    name (the plus button), a line on these sides names it. Words the steps never use ("scroll
    down") say nothing either way."""
    same = [line for line in placed if line.sides == sides]
    named = {thing for thing in things if _share({thing}, known_keys)}
    return bool(same) and (not named or any(_share(named, line.things) for line in same))


def asks_where(said: str) -> bool:
    """Whether the caller asks where something is or says they cannot see or find it."""
    return (
        says_stuck(said)
        or bool(_CANT_SEE.search(said))
        or (asks_question(said) and bool(_ASKS_WHERE.search(said)))
    )


def _clashing_place(
    sides: frozenset[str], things: set[str], earlier: Sequence[_Placed]
) -> str | None:
    """An earlier sentence putting one of `things` on the opposite side, quoted."""
    for line in earlier:
        if _share(things, line.things) and any(_OPPOSITE[side] in sides for side in line.sides):
            return line.said
    return None


#: A clock hour or a part of the day, in a call-back's words.
_HOUR_SAID: Final = _LivePattern(
    lambda: _extend(
        r"\b\d{1,2}(?:[:.]\d{2})?\s*(?:a\.?m\b\.?|p\.?m\b\.?)|\bo'?clock\b|\bnoon\b|"
        r"\b(?:morning|afternoon|evening|night|tonight)\b|\bat \d{1,2}\b",
        "turn_checks._HOUR_SAID",
    ),
    re.IGNORECASE,
)
_YOUR_CHOICE: Final = _LivePattern(
    lambda: _extend(
        r"\bany ?time\b|\bwhenever\b|\byour (?:choice|wish)\b|\bas you like\b",
        "turn_checks._YOUR_CHOICE",
    ),
    re.IGNORECASE,
)
#: The caller asking to be called again in English words `script_lint.offers_call_back`
#: does not list, which it reads in the agent's offer ("call you back").
_CALL_ME_BACK: Final = re.compile(
    r"\b(?:call|ring|phone) me (?:back|later|again|tomorrow|after|in)\b", re.IGNORECASE
)
_CALL_WORD: Final = _LivePattern(
    lambda: _extend(r"\bcall\b|\bring\b|\btalk\b|\bspeak\b", "turn_checks._CALL_WORD"),
    re.IGNORECASE,
)


def chosen_call_back_time(reply: str) -> str | None:
    """A statement in `reply` naming the hour of a call ("I'll call you at ten in the
    morning"), quoted, or None. A question offering an hour asks; it chooses nothing."""
    return next(
        (
            s
            for s in sentences(reply)
            if not is_question(s) and _HOUR_SAID.search(s) and _CALL_WORD.search(s)
        ),
        None,
    )


_EN_NEXT_WORDS: Final = ("next", "then", "and then", "what next", "what now", "after that")
_NEXT_LINE: Final = _Live(
    lambda: re.compile(
        _phrases((*_EN_NEXT_WORDS, *_word_list("turn_checks._NEXT_WORDS"))), re.IGNORECASE
    )
)


def bare_line(said: str) -> bool:
    """A caller line that only acknowledges or asks to move on ("OK.", "Next."): heard, but
    it says nothing of what they see."""
    words = " ".join(_words(said))
    return bool(words) and (only_reaction(said) or _NEXT_LINE().fullmatch(words) is not None)


def gives_action(reply: str) -> bool:
    """Whether `reply` gives the caller a thing to do, in a sentence that is not a question."""
    return any(not is_question(s) and names_caller_action(s) for s in sentences(reply))


def _quoted_names(text: str) -> set[str]:
    return {m.group(1).strip().casefold() for m in _QUOTED_NAME.finditer(text)}


def _gives_step(reply: str, action: str) -> bool:
    """Whether `reply` gives the step whose action is `action`: a name of the action in
    quotes said in quotes, or a name of it said in any letters."""
    if _quoted_names(reply) & _quoted_names(action):
        return True
    return _share(_word_keys(reply), _word_keys(action))


def procedure_waits(script: CallScript | None) -> tuple[tuple[str, str], ...]:
    """Each small step of `script` that waits for something, as (action, what it waits for),
    in the order the script walks them."""
    if script is None:
        return ()
    return tuple(
        (step.action, step.wait_for)
        for stage in script.stages
        for step in stage.procedure
        if step.wait_for.strip()
    )


_NOT_THAT: Final = _LivePattern(
    lambda: _extend(
        r"\bnot\b|\bdon'?t want\b|\bno longer\b|\binstead of\b", "turn_checks._NOT_THAT"
    ),
    re.IGNORECASE,
)
_WANTS_THIS: Final = _LivePattern(
    lambda: _extend(
        r"\bi (?:want|need|prefer)\b|\bi'?d (?:like|prefer|rather)\b|\bchange (?:it )?to\b|"
        r"\bswitch (?:it )?to\b",
        "turn_checks._WANTS_THIS",
    ),
    re.IGNORECASE,
)
_CHOICE_CLAUSE: Final = re.compile(r"[,;]|\s+but\s+", re.IGNORECASE)


def changed_choice(said: str, said_before: str) -> frozenset[str] | None:
    """What the caller now wants instead of an earlier choice ("not Telugu, I want English"),
    as the name skeletons of the wanted part, or None. A change only when one part of a
    sentence turns down something the agent said earlier on the call and another says what
    they want: "I don't want it, I want to stop" turns down nothing named before."""
    earlier = _word_keys(said_before)
    for sentence in sentences(said):
        parts = [p for p in _CHOICE_CLAUSE.split(sentence) if p.strip()]
        refused = [p for p in parts if _NOT_THAT.search(p) and not _WANTS_THIS.search(p)]
        wanted = [p for p in parts if _WANTS_THIS.search(p) and not _NOT_THAT.search(p)]
        if not refused or not wanted or not any(_share(_word_keys(p), earlier) for p in refused):
            continue
        refused_keys = {k for p in refused for k in _word_keys(p)}
        keys = {
            k
            for p in wanted
            for w in _words(_WANTS_THIS.sub(" ", p))
            if (k := _name_key(w)) is not None and not _share({k}, refused_keys)
        }
        if keys:
            return frozenset(keys)
    return None


#: English negations `_NOT_THAT` leaves to the founder's words or does not need for a choice:
#: "I don't know English" asks for nothing.
_EN_NEGATION: Final = re.compile(r"n['\u2019]?t\b|\bcannot\b|\bno\b|\bnever\b", re.IGNORECASE)


def asks_for_english(said: str) -> bool:
    """Whether the caller asks for English, or says they follow it: a clause naming English,
    in any letters ("in English please", the word said in Telugu or Hindi letters, matched by
    its sound), that turns nothing down. The in-call rule keeps the greeting's language "until
    asked" (`calevate_shared.engine._SWITCH_RULE`), so a reply in English to it is right."""
    english = sound_key("English")
    for sentence in sentences(said):
        for part in _CHOICE_CLAUSE.split(sentence):
            if _NOT_THAT.search(part) or _EN_NEGATION.search(part):
                continue
            if any(sound_key(word).startswith(english) for word in _words(part)):
                return True
    return False


_THANKS: Final = _LivePattern(lambda: _extend(r"\bthank", "turn_checks._THANKS"), re.IGNORECASE)


def conversation_problems(
    exchanges: Sequence[Exchange],
    *,
    number_known: bool = True,
    known: str = "",
    opening: str = "",
    manifest: CapabilityManifest | None = None,
    today: date | None = None,
    prior_contact: bool | None = None,
    presumed: Sequence[str] = (),
    language: str = "",
    waits: Sequence[tuple[str, str]] = (),
) -> list[TurnProblem]:
    """The problems only a whole conversation shows, each kind once, in order.

    `number_known` is False only for a call whose number the network hid (D-746), where
    asking for a number is right. `known` is what the agent was given (its
    script and facts), which may say where its callers come from (D-888). `opening` is what
    the engine said before the first exchange, when it is not one of `exchanges`: a real
    call's greeting, against which every later reply is judged for asking it again (D-912).
    `manifest` is what the agent can do, against which a promise is judged, and `today` the
    IST date a stated weekday is checked against (D-945); either None skips its check.
    `prior_contact` is whether this person had an enquiry or a call with the business before
    this one; only False judges a reply that claims they did, and None skips it.
    `presumed` are the lines of script steps reached by callers they do not fit
    (`script_lint.presumed_lines`); a reply saying one is the script's failure. `language`
    is the agent's language tag; a stall is judged only where `hears_stalls` holds for it.
    `waits` are the script's small steps that wait for something (`procedure_waits`), in
    order; a bare "OK" or "next" at one of them, answered with the next action, moved on
    before the step was done. Where a button is, said after "where is it?", is judged only
    against a non-empty `known`.
    """
    opening_questions = [s for s in sentences(opening) if is_question(s)]
    known_keys = frozenset(_word_keys(known))
    known_places = _placed_lines(known)
    placed: list[_Placed] = []
    call_back_asked = False
    caller_timed = False  # the caller named an hour, or left it to the agent
    next_wait = 0
    waiting: str | None = None  # the action of the step waiting on the caller
    offered: set[int] = set()
    found: dict[str, TurnProblem] = {}
    acted = False
    caller_raised_number = False
    awaiting: int | None = None  # digits given since the agent asked for a number
    previous_reply = ""
    earlier_sentences: list[str] = []
    said_before = ""
    caller_lines = ""
    searched = False
    caller_asked = False
    history_backed = prior_contact is not False or bool(
        _CLAIMS_HISTORY.search(known) or _ENQUIRY_WORDS.search(known)
    )
    name_given = False
    offers: list[bool] = []  # one per spoken reply: did it ask "anything else?"
    for position, exchange in enumerate(exchanges):
        said, reply = exchange.said, exchange.reply
        name_given = name_given or bool(_GIVES_NAME.search(said))
        acted = acted or any(not _LOOKUP_TOOL.search(tool) for tool in exchange.tools)
        caller_raised_number = caller_raised_number or bool(
            _PHONE_NUMBER.search(said) or _OTHER_NUMBER.search(said)
        )
        if awaiting is not None:
            awaiting += _digit_count(said)
        elif _PHONE_NUMBER.search(said) or _OTHER_NUMBER.search(said):
            awaiting = _digit_count(said)
        if not reply.strip():
            continue
        restarted = (
            (None if previous_reply else opened_again(reply))
            or greeted_midway(reply)
            or asked_opening_again(reply, opening_questions)
        )
        if restarted:
            found.setdefault("opened_again", TurnProblem("opened_again", restarted))
        offers.append(offers_more(reply) and not _CALLER_DONE_WITH_TOPIC.search(said))
        if offers[-1] and sum(offers[-OFFERS_MORE_WINDOW:]) >= 2:
            found.setdefault(
                "offered_more_too_soon",
                TurnProblem(
                    "offered_more_too_soon",
                    f"It asked whether they needed anything else twice in "
                    f"{OFFERS_MORE_WINDOW} replies. It asks once a topic is done; while the "
                    "caller is in the middle of something, it ends on the next step.",
                ),
            )
        # "Anything else?" once a call (HOW TO SPEAK): asked again however far apart, it is
        # the same fault. An offer after the caller's thanks is the close and not counted.
        elif offers[-1] and sum(offers) >= 2:
            found.setdefault(
                "offered_more_too_soon",
                TurnProblem(
                    "offered_more_too_soon",
                    f"It asked whether they needed anything else {sum(offers)} times on this "
                    "call. It asks once, when the task is done, and then closes.",
                ),
            )
        # D-1022: "that's all" is the cue to close, so offering more after it is the same
        # fault, which the window above cannot see (a done-with-topic line is not counted).
        if offers_more(reply) and caller_signs_off(said):
            found.setdefault(
                "offered_more_too_soon",
                TurnProblem(
                    "offered_more_too_soon",
                    f"The caller said {_quoted(said)} and it asked whether they needed anything "
                    "else. When the caller says that is all, it closes.",
                ),
            )
        said_next = exchanges[position + 1].said if position + 1 < len(exchanges) else ""
        if stalled(said, reply, said_next, language=language):
            found.setdefault(
                "stalled",
                TurnProblem(
                    "stalled",
                    f"After the caller said {_quoted(said)} it said only {_quoted(reply)}, and "
                    "the caller had to ask what came next. A turn ends on a question or the next "
                    "step unless the call is closing.",
                ),
            )
        # An answer that names none of the numbers offered ("టీవీహెచ్కే" to "two or three
        # BHK?") taken as one of them.
        picked = (
            None
            if not offered or _number_values(said)
            else next(
                (s for s in sentences(reply) if not is_question(s) and _number_values(s) & offered),
                None,
            )
        )
        if picked:
            found.setdefault(
                "picked_for_them",
                TurnProblem(
                    "picked_for_them",
                    f"The caller's answer, {_quoted(said)}, named none of the options it offered, "
                    f"and it took one ({_quoted(picked)}). An unclear answer is asked again.",
                ),
            )
        # A call-back hour is the caller's to name (HOW TO SPEAK: "never guess, pick for
        # them"); "in two days" turned into "Tuesday at ten in the morning" chose the hour.
        call_back_asked = (
            call_back_asked or offers_call_back(said) or bool(_CALL_ME_BACK.search(said))
        )
        caller_timed = caller_timed or bool(_HOUR_SAID.search(said) or _YOUR_CHOICE.search(said))
        chosen = (
            chosen_call_back_time(reply)
            if not caller_timed and (call_back_asked or offers_call_back(reply))
            else None
        )
        if chosen:
            found.setdefault(
                "picked_for_them",
                TurnProblem(
                    "picked_for_them",
                    f"The caller asked for a call back without saying a time, and it chose one "
                    f"({_quoted(chosen)}). It asks which day and time suit them and books "
                    "exactly that.",
                ),
            )
        looked_up = any(_LOOKUP_TOOL.search(tool) for tool in exchange.tools)
        where_asked = asks_where(said)
        for sentence in sentences(reply):
            sides = screen_places(sentence)
            if not sides:
                continue
            things = _named_things(sentence, known_keys)
            if (
                where_asked
                and known.strip()
                and not looked_up
                and not _backed_place(sides, things, known_places, known_keys)
            ):
                found.setdefault(
                    "guessed_place",
                    TurnProblem(
                        "guessed_place",
                        f"Asked where something was, it said {_quoted(sentence)}, which "
                        "nothing it was given says. It asks what they see on the screen and "
                        "guides them from that.",
                    ),
                )
            clash = _clashing_place(sides, things, placed)
            if clash:
                found.setdefault(
                    "changed_place",
                    TurnProblem(
                        "changed_place",
                        f"It said {_quoted(clash)} and later {_quoted(sentence)}: the same "
                        "thing in two different places on the screen. It says where something "
                        "is only when its steps or facts say so.",
                    ),
                )
            placed.append(_Placed(sides, frozenset(things), sentence))
        wanted = changed_choice(said, said_before)
        if wanted and gives_action(reply) and not _share(_word_keys(reply), wanted):
            found.setdefault(
                "ignored_change",
                TurnProblem(
                    "ignored_change",
                    f"The caller changed an earlier choice ({_quoted(said)}) and it carried "
                    f"on ({_quoted(reply)}). It takes them back to change it first, then goes "
                    "on from where they were.",
                ),
            )
        # A step that waits for what the caller sees is done only when they say it; a bare
        # "OK" or "next" answered with the next action left it (HOW TO SPEAK: "A bare 'OK' is
        # not done").
        if waiting is not None and gives_action(reply) and not _gives_step(reply, waiting):
            if bare_line(said):
                found.setdefault(
                    "moved_on_unconfirmed",
                    TurnProblem(
                        "moved_on_unconfirmed",
                        f"A step waits for what they see, and on {_quoted(said)} it gave the "
                        f"next action ({_quoted(reply)}). It asks what they see first.",
                    ),
                )
            waiting = None
        step = next(
            (i for i in range(next_wait, len(waits)) if _gives_step(reply, waits[i][0])), None
        )
        if step is not None:
            waiting, next_wait = waits[step][0], step + 1
        offered = {value for s in sentences(reply) for value in _offered_numbers(s)}
        recalled = false_recall(reply, said_before)
        if recalled:
            found.setdefault(
                "false_recall",
                TurnProblem(
                    "false_recall",
                    f"It said it had already told the caller {_quoted(recalled)}, but it had "
                    "not said that earlier. It must never present a figure as agreed.",
                ),
            )
        said_before = f"{said_before} {reply}"
        caller_lines = f"{caller_lines} {said}"
        # After a knowledge search the reply may be quoting what it found, which `known`
        # does not hold, so only a reply with nothing looked up is judged.
        searched = searched or any(_LOOKUP_TOOL.search(tool) for tool in exchange.tools)
        invented = None if searched else _invented_source(reply, f"{known} {caller_lines}")
        if invented:
            found.setdefault(
                "invented_source",
                TurnProblem(
                    "invented_source",
                    f"It named a website or listing to the caller, {_quoted(invented)}, that "
                    "neither the caller nor its facts mentioned. It says only what its facts "
                    "or the caller said.",
                ),
            )
        label = invented_label(reply, f"{known} {caller_lines}") if known.strip() else None
        if label and not searched:
            found.setdefault(
                "invented_label",
                TurnProblem(
                    "invented_label",
                    f"It named {_quoted(label)} on the caller's screen, which nothing it was "
                    "given says. It names only what its steps give and otherwise asks what "
                    "they see.",
                ),
            )
        claim = (
            unbacked_thing(reply, f"{known} {caller_lines}")
            if known.strip() and not searched
            else None
        )
        if claim:
            what, words = claim
            found.setdefault(
                "unbacked_claim",
                TurnProblem(
                    "unbacked_claim",
                    f"It told the caller about {what} ({_quoted(words)}), which nothing it was "
                    "given says. It says only what its facts or the caller said.",
                ),
            )
        caller_asked = caller_asked or asks_question(said)
        history_backed = history_backed or bool(_CALLER_HISTORY.search(said))
        history = None if history_backed else false_history(reply, caller_asked=caller_asked)
        if history:
            found.setdefault(
                "false_history",
                TurnProblem(
                    "false_history",
                    f"It told the caller {_quoted(history)}, but there is no earlier enquiry "
                    "or call from them on file. It never says a caller enquired or spoke to "
                    "the business before unless the call's details say so.",
                ),
            )
        presumed_line = said_presumed_line(reply, presumed)
        if presumed_line:
            found.setdefault(
                "presumed_state",
                TurnProblem(
                    "presumed_state",
                    f"It said {_quoted(presumed_line)}, the line of a step that takes as given "
                    "that the caller uses it, and the script reaches that step with callers "
                    "who have not said so. The script should ask first and branch on the "
                    "answer.",
                ),
            )
        stacked = _stacked_after_who(said, reply)
        if stacked:
            found.setdefault(
                "stacked_after_who",
                TurnProblem(
                    "stacked_after_who",
                    f"Asked who is calling, it answered and then asked {_quoted(stacked)}. "
                    "It should say who and why in one line and wait.",
                ),
            )
        if name_given and not _GIVES_NAME.search(said) and _ASKS_NAME.search(reply):
            found.setdefault(
                "reasked_name",
                TurnProblem(
                    "reasked_name",
                    "It asked for the caller's name after the caller had already said it.",
                ),
            )
        promise = None if manifest is None else unbacked_promise(reply, manifest)
        if promise:
            found.setdefault(
                "unbacked_promise",
                TurnProblem(
                    "unbacked_promise",
                    f"It promised {promise}. It should take the details for the team instead.",
                ),
            )
        weekday = None if today is None else wrong_weekday(reply, today)
        if weekday:
            found.setdefault(
                "wrong_weekday",
                TurnProblem(
                    "wrong_weekday",
                    f"It said {_quoted(weekday)}, but that weekday and date do not match. It "
                    "should take dates from the days listed for this call.",
                ),
            )
        if claims_done(reply, caller_said=said) and not acted:
            found.setdefault(
                "unconfirmed_action",
                TurnProblem(
                    "unconfirmed_action",
                    "It said something was done (saved, noted, booked or sent) when none of "
                    "its actions did it. It should say what happens next instead.",
                ),
            )
        # Part of a number is taken as all of it when the reply wraps up on it, reads it back,
        # asks whether it is right, or simply does not ask for the rest: "I'll send it to
        # 9876" (27 Oct 2026) promised an action on four digits, and "తొమ్మిది ఎనిమిది ఏడు
        # ఆరు. ఈ నంబర్ కరెక్టేనా?" (28 Oct 2026, D-910) asked to confirm them.
        if (
            awaiting is not None
            and 0 < awaiting < MOBILE_DIGITS
            and (
                _WRAPS_UP.search(reply)
                or claims_done(reply)
                or _GOODBYE.search(reply)
                or _digit_count(reply)
                or _CONFIRMS.search(reply)
                or not _ASKS_FOR_REST.search(reply)
            )
        ):
            found.setdefault(
                "partial_number",
                TurnProblem(
                    "partial_number",
                    f"It was given {awaiting} digits of a phone number and treated them as "
                    "the number. A mobile number has ten: it should say how many are missing "
                    "and ask for them, never read part of one back or ask to confirm it.",
                ),
            )
        if number_known and not caller_raised_number and _asks_for_number(reply):
            found.setdefault(
                "asked_known_number",
                TurnProblem(
                    "asked_known_number",
                    "It asked for a phone number it already has, the one this call is on. "
                    "At most it may ask whether to use this same number.",
                ),
            )
        # A goodbye is wrong after a line that asks, and after one that does not close when
        # the caller carried on talking. Without either, the caller let the call end: a line
        # that closes in words the closing list does not hold ("OK, enough for now") reads
        # as that, never as "still asking" (D-970).
        if (
            _GOODBYE.search(reply)
            and said.strip()
            and (caller_asks(said) or (not _closes_call(said) and _carried_on(exchanges, position)))
        ):
            found.setdefault(
                "goodbye_while_asking",
                TurnProblem(
                    "goodbye_while_asking",
                    "It said goodbye while the caller was still talking or asking something.",
                ),
            )
        # Only after a line that asked nothing ("సరే"): re-asking after answering the caller's
        # own question is how a conversation gets back on track.
        again = (
            None
            if _ASKS_REPEAT.search(said) or asks_question(said)
            else asked_again(reply, previous_reply)
        )
        if again:
            found.setdefault(
                "asked_again",
                TurnProblem(
                    "asked_again",
                    f"After the caller said {_quoted(said)} it asked {_quoted(again)} again "
                    "word for word. A question left unanswered is asked once more as one "
                    "question, in new words.",
                ),
            )
        reworded = (
            None
            if again or _ASKS_REPEAT.search(said) or asks_question(said) or not said.strip()
            else asked_answered(reply, previous_reply)
        )
        if reworded:
            found.setdefault(
                "asked_answered",
                TurnProblem(
                    "asked_answered",
                    f"The caller answered with {_quoted(said)} and it asked {_quoted(reworded)}, "
                    "the same question again with more added. It takes the answer, or asks "
                    "what they meant in new words.",
                ),
            )
        again_in_new_words = (
            None
            if _ASKS_REPEAT.search(said) or asks_question(said) or says_stuck(said)
            else restated(reply, previous_reply)
        )
        if again_in_new_words:
            found.setdefault(
                "restated",
                TurnProblem(
                    "restated",
                    f"After the caller said {_quoted(said)} it said "
                    f"{_quoted(again_in_new_words)}, what its last reply had just said. It "
                    "takes what they said and moves on, or closes.",
                ),
            )
        # A caller who asks to hear it again is `repeated_turn`'s, judged on the whole turn.
        repeated = None if asks_to_repeat(said) else _said_again(reply, earlier_sentences)
        if repeated:
            found.setdefault(
                "said_again",
                TurnProblem(
                    "said_again",
                    f"After the caller said {_quoted(said)} it said {_quoted(repeated)} again, "
                    "a line it had already said on this call. With no clear reply it tries "
                    "once in other words, then offers what comes next and closes.",
                ),
            )
        earlier_sentences += sentences(reply)
        if previous_reply and _ASKS_REPEAT.search(said) and same_reply(reply, previous_reply):
            found.setdefault(
                "repeated_turn",
                TurnProblem(
                    "repeated_turn",
                    "Asked to say it again, it repeated the whole turn word for word. It "
                    "should say it again shorter and simpler.",
                ),
            )
        # Digits keep adding up while the number is taken a few at a time ("and the rest?");
        # a reply that wraps up ends it.
        if _asks_for_number(reply):
            awaiting = awaiting or 0
        elif awaiting is not None and (
            _WRAPS_UP.search(reply) or claims_done(reply) or _GOODBYE.search(reply)
        ):
            awaiting = None
        previous_reply = reply
    stock = _stock_opener([e.reply for e in exchanges if e.reply.strip()])
    if stock:
        said, times = stock
        found.setdefault(
            "same_opening",
            TurnProblem(
                "same_opening",
                f"It opened {times} replies with {_quoted(said)}. A reaction should fit what "
                "the caller said, and is often not needed at all.",
            ),
        )
    ending = _stock_closer([e.reply for e in exchanges if e.reply.strip()])
    if ending:
        said, times = ending
        found.setdefault(
            "same_closing",
            TurnProblem(
                "same_closing",
                f"It ended {times} replies with {_quoted(said)}. Each reply ends on its own "
                "question or next step, in new words.",
            ),
        )
    return list(found.values())


__all__ = [
    "JOB_KINDS",
    "MAX_SENTENCES",
    "MOBILE_DIGITS",
    "NUMBER_READ_DIGITS",
    "OFFERS_MORE_WINDOW",
    "SOUND_KINDS",
    "Exchange",
    "TurnProblem",
    "answers_in_english",
    "asked_again",
    "asked_opening_again",
    "asks_for_english",
    "asks_name",
    "asks_question",
    "asks_to_repeat",
    "asks_where",
    "bare_line",
    "bracketed",
    "caller_asks",
    "caller_says_done",
    "caller_signs_off",
    "changed_choice",
    "chosen_call_back_time",
    "claims_done",
    "claims_said_before",
    "content_words",
    "conversation_problems",
    "false_history",
    "false_recall",
    "formal_swaps",
    "gives_action",
    "greeted_midway",
    "is_question",
    "offers_more",
    "only_reaction",
    "opened_again",
    "procedure_waits",
    "reaction_lead",
    "said_again",
    "same_reply",
    "says_goodbye",
    "screen_places",
    "sentences",
    "sound_key",
    "sounds_alike",
    "stalled",
    "suggested_answer",
    "turn_problems",
    "without_reaction",
    "word_checks_note",
    "wrong_weekday",
]
