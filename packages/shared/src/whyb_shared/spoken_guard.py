"""The deterministic language rules for text an AI WRITES into a script or a test (D-831).

Two rules, one per kind of text:

* A line somebody SAYS on a call (the agent's opening, a step's example line, sample phrases,
  the example call, a practice caller's line, a business's example line) uses the everyday
  word, never the textbook one `spoken_style.json` lists. `textbook_words` is the one matcher:
  the test loop's reply check (`agents/turn_checks.formal_swaps`) reads it too, so a word the
  founder adds to the list is caught everywhere at once.
* An INSTRUCTION to the in-call model (the business line, the role, the goal, a step's
  instruction, an objection's answer, the ending, the tone) is plain English, because the
  in-call model follows English instructions best and the caller never hears them (founder,
  19 Oct 2026, language-pack decision). Written in Telugu, those fields also carried the very
  textbook words the platform removes from speech. `has_indic_letters` is that check.

Both bind the AI's output only. The owner may type anything into their own script: nothing
here is called from a save path, and an edit is checked only on the fields the AI changed.

`generation_guidance` is the one place a model that writes spoken lines gets the language's
spoken guidance from, so the per-language packs replace its body and every writer follows.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from typing import Final, Literal

from whyb_shared.call_script import substitute_variables
from whyb_shared.call_words import Live as _Live
from whyb_shared.call_words import LivePattern as _LivePattern
from whyb_shared.call_words import extend as _extend
from whyb_shared.call_words import say as _say
from whyb_shared.call_words import words as _words
from whyb_shared.spoken_marks import INDIC_LETTER, bracket_in, without_glosses
from whyb_shared.spoken_style import (
    caller_guidance,
    english_in_own_letters,
    pack_facts_rule,
    pack_lines,
    shipped_pack_choice,
    style_for,
    writer_guidance,
)


def _starts_word(text: str, at: int) -> bool:
    """Indic letters carry combining marks, so `\\b` does not mark a word start: a word counts
    when it opens the text or follows whitespace, a separator or any punctuation (Unicode P*
    and Z*), so curly quotes, dashes, a slash and an ellipsis count as the ASCII marks do.
    `re` has no Unicode property classes, hence a predicate rather than a lookbehind."""
    if at == 0:
        return True
    before = text[at - 1]
    return before.isspace() or unicodedata.category(before)[0] in "PZ"


def _uses_word(text: str, word: str) -> bool:
    # Case-insensitive (PIP-11): "kindly" mid-sentence is the same textbook word as "Kindly".
    # A listed word also matches the start of a longer word ("revert" in "reverting"); whether
    # it should is the founder's open question, pinned per language in the tests.
    found = re.finditer(re.escape(word), text, re.IGNORECASE)
    return any(_starts_word(text, m.start()) for m in found)


def textbook_words(text: str, tag: str | None) -> list[tuple[str, str]]:
    """(textbook word, what people say instead) for each word of the language's spoken-style
    list that `text` uses, in the list's order. Empty for a language with no list."""
    style = style_for(tag)
    if style is None or not text:
        return []
    return [(formal, spoken) for formal, spoken in style.word_swaps if _uses_word(text, formal)]


def _ends_word(text: str, at: int) -> bool:
    return at == len(text) or text[at].isspace() or unicodedata.category(text[at])[0] in "PZ"


def spoken_swapped(text: str, tag: str | None, *, allowed: str = "") -> str:
    """`text` with each textbook word that stands as a whole word, and whose swap is right in any
    sentence (`LanguageStyle.speech_swaps`), replaced by the spoken form the language's list
    gives, where that form is a word to say rather than an instruction ("(say what you will
    do)"). A word with a suffix joined to it is left for the model: the suffix belongs to the
    textbook form. A word in `allowed` (the
    owner's own) is kept. Swapping here rather than sending the line back means a writer
    never fails a draft over a word the founder's list already says how to replace."""
    style = style_for(tag)
    if style is None or not text:
        return text
    owners = set(textbook_words(allowed, tag))
    out = text
    for formal, spoken in style.speech_swaps:
        if (formal, spoken) in owners or not _uses_word(text, formal):
            continue
        if spoken.startswith("("):
            if _LEAVE_OUT not in spoken:
                continue
            # The list says the word may simply go ("please", "of", "and"): dropped with the
            # space or comma that set it apart, so no sentence fails over it.
            spoken = ""
        pieces: list[str] = []
        last = 0
        for found in re.finditer(re.escape(formal), out, re.IGNORECASE):
            if _starts_word(out, found.start()) and _ends_word(out, found.end()):
                pieces += [out[last : found.start()], spoken]
                last = found.end()
                # The everyday form may end on the polite word the line goes on with.
                _, joined, polite = spoken.rpartition(" ")
                again = re.match(rf"\s+{re.escape(polite)}", out[last:]) if joined else None
                if again is not None and _ends_word(out, last + again.end()):
                    last += again.end()
        out = "".join(pieces) + out[last:]
    return _tidied(out) if out != text else text


#: How the spoken-style list says a textbook word may be left out: the one instruction of
#: the list code can carry out itself.
_LEAVE_OUT: Final = "leave it out"


def _tidied(text: str) -> str:
    """`text` without the gap a dropped word leaves: a doubled space, a space before a
    punctuation mark, a comma said twice or opening the line."""
    out = re.sub(r"\s{2,}", " ", text)
    out = re.sub(r"\s+([,.!?;:\N{DEVANAGARI DANDA}])", r"\1", out)
    out = re.sub(r",(?:\s*,)+", ",", out)
    return re.sub(r"^[\s,]+", "", out).strip()


def textbook_note(swaps: Sequence[tuple[str, str]]) -> str:
    """The words and their spoken forms as one phrase: “మరియు” (join with ఇంకా, or leave it
    out); “వివరాలు” (say “details”)."""
    return "; ".join(
        f"“{formal}” ({spoken.strip('()') if spoken.startswith('(') else f'say “{spoken}”'})"
        for formal, spoken in swaps
    )


def textbook_problem(where: str, text: str, tag: str | None, *, allowed: str = "") -> str | None:
    """A problem naming the field and each textbook word with its spoken form, for a model's
    repair; None when the line is clean. A word that also appears in `allowed` (the owner's
    own words the line was written from) is the owner's, not the model's, and is not named."""
    owners = set(textbook_words(allowed, tag))
    swaps = [swap for swap in textbook_words(text, tag) if swap not in owners]
    if not swaps:
        return None
    return f"{where}: uses textbook words callers do not say: {textbook_note(swaps)}"


def has_indic_letters(text: str) -> bool:
    return bool(INDIC_LETTER.search(text))


#: The languages whose spoken lines write every word in the language's own letters, English
#: words included (D-861): the rows of `spoken_style.json` marked `english_in_own_letters`.
#: Hindi only: Telugu went back to English words in English letters (founder, 20 Nov 2026),
#: after a Varsha call on which "call" and "app" written in Telugu letters came out wrong, so
#: a Telugu line may carry English letters and is never refused for them. The staged
#: languages keep Latin-letter loanwords until the founder rules on them, and English has no
#: other letters.
OWN_LETTER_LANGUAGES: Final = english_in_own_letters()
_LATIN_WORD: Final = re.compile(r"[A-Za-z]+")


def latin_words(text: str, tag: str | None, *, names: Sequence[str] = ()) -> list[str]:
    """The words of a spoken line written in English letters where its language writes them
    in its own (D-861), in order and once each. `names` (the business's and the agent's) are
    left as written: their spoken forms are not built yet (D-861's open item)."""
    if not tag or tag.split("-")[0].lower() not in OWN_LETTER_LANGUAGES:
        return []
    # A merge field (`{{lead_name}}`, a list column) is replaced by the dial before anything
    # is spoken, so its key is never heard; the person's name it holds is a name like `names`.
    text = substitute_variables(text, {})
    for name in sorted((n.strip() for n in names if n.strip()), key=len, reverse=True):
        text = re.sub(re.escape(name), " ", text, flags=re.IGNORECASE)
    return list(dict.fromkeys(_LATIN_WORD.findall(text)))


#: How a suffix or particle is written (F-5, founder's production call of 5 Nov 2026: a question
#: particle written as its own word was read apart by the voice). One sentence for the in-call
#: prompt's HOW TO SPEAK bullet (`engine._WRITTEN_FORM_BULLET`) and for every writer of lines
#: (`SPOKEN_LINE_RULES`), so the opening the engine speaks word for word is held to what the
#: in-call model is. In English, naming no language's words: the founder's example for a
#: language is its `written_form` slot in `spoken_style.json`.
#: "As the language's print does", not "always": Telugu print joins a case marker to an
#: English loanword (Eenadu, Sakshi, News18 Telugu, BBC Telugu and WhatsApp's Telugu blog: 453
#: markers joined after a virama with a zero-width non-joiner, 2 written apart, on their pages
#: of 9 Nov 2026), while standard Hindi writes a case marker apart from a noun and joins it
#: to a pronoun (the Central Hindi Directorate's spelling rule, as reproduced by
#: bharatdiscovery.org, read 9 Nov 2026), so "always joins" was wrong for Hindi. Evidence and
#: the quoted rule: docs/evidence/speech-naturalness-2026-11-09/PRESUPPOSITION.md.
WRITTEN_FORM_RULE: Final = (
    "Join a suffix, particle or vowel to its word as the language's print does."
)

#: How a written line is marked for the voice, for every model that writes lines the agent says
#: or that show how a call sounds (`generation_guidance`, and writers whose brief has no guide).
#: Writer-only, so it costs the in-call prompt nothing (its own HOW TO SPEAK says the same
#: things more tersely). Evidence, read 9 Nov 2026 (`docs/evidence/speech-naturalness-
#: 2026-11-09/RESEARCH.md` P1-P6): Cartesia reads natural punctuation as its main pacing control
#: and asks that each transcript end with ".", "?" or "!" (docs.cartesia.ai sonic-3 prompting-
#: tips); speech made one sentence at a time cuts at a full stop, so "Dr." stops halfway; phone
#: numbers as digits separated by commas, never full stops (prompting-tips, Sonic 3.5 change);
#: amounts in words, because a written "₹1,200" is read unreliably. The ban on ellipses is the
#: founder's ear (D-921). 20 Nov 2026: "a comma every few words" became commas only where the
#: sentence needs one, none in the first sentence. Cartesia: "Full sentences sound more natural than
#: isolated fragments" and heavy preprocessing hurts (prompting-tips and sonic-3-to-sonic-3-5, read
#: 20 Nov 2026), and an early comma sends a fragment. Digits in groups with a comma between groups
#: is Cartesia's format since Sonic 3.5 (same page).
SPOKEN_LINE_RULES: Final = (
    "Every line written for the agent to say, or to show how a call sounds, is read aloud in "
    "pieces, so write whole sentences, one idea each, punctuated as ordinary prose: a comma "
    "only where the sentence needs one, never to add a pause, none in the first sentence, and "
    "every sentence ends with a full stop (or the language's own), a question mark on every "
    'question, or now and then "!". '
    f"{WRITTEN_FORM_RULE} No ellipses, dashes, brackets, slashes, quotation marks, dotted "
    "abbreviations, markdown, bullets, emoji or symbols such as the rupee sign; capitals only "
    "for initials. Amounts and numbers in words, the way people say them; a phone number, OTP "
    "or code inside a sentence, never alone, digit by digit in groups as people say them, a "
    "comma between groups, never a full stop."
)

#: The opening-line rules in the words both the writer's instruction and the problems sent
#: back for its repair use, so the model is told a rule and refused for it in one sentence.
OWN_LETTERS_RULE: Final = "write every word in the language's own letters, English words too"
TEXTBOOK_RULE: Final = (
    "never a textbook word callers do not say: the spoken-style guide lists each with the "
    "word to say instead"
)
QUESTION_END_RULE: Final = (
    "end on a question with a “?”, so the caller knows it is their turn to speak"
)
INTRODUCED_GREETING_RULE: Final = (
    "the agent's introduction just before it already greeted, so start with why you are "
    "calling or with the question"
)
INTRODUCED_NAMES_RULE: Final = (
    "the agent's introduction just before it already said who is calling and from which "
    "business, so leave the names out"
)
UNINTRODUCED_RULE: Final = (
    "nothing is said before this line, so greet the caller or say which business this is"
)


def latin_word_problem(
    where: str, text: str, tag: str | None, *, names: Sequence[str] = ()
) -> str | None:
    """A problem naming each English-letter word of a spoken line, for a model's repair;
    None when every word is in the language's own letters."""
    found = latin_words(text, tag, names=names)
    if not found:
        return None
    quoted = ", ".join(f"“{word}”" for word in found)
    return f"{where}: writes {quoted} in English letters; {OWN_LETTERS_RULE}"


#: Four or more English-letter words in a row: a sentence in English, not a product name.
ENGLISH_RUN: Final = re.compile(r"(?:\b[A-Za-z][A-Za-z']*\b[\s,.?!]+){3,}\b[A-Za-z][A-Za-z']*\b")
OWN_SCRIPT_RULE: Final = (
    "written in the call language's own letters, with no sentence in English; an English "
    "word callers say may stay"
)


def own_script_problem(
    where: str, text: str, language: str | None, *, names: Sequence[str] = ()
) -> str | None:
    """In a call that is not in English, a line with none of its language's letters, or with
    an English sentence in it (production, 26 Nov 2026: a Telugu opening came back as
    romanised Telugu with "We are calling to help you install and start using the app.").
    Single English words stay: the reviewed spoken style keeps some in Telugu (D-861's
    20 Nov reversal). `latin_word_problem` is the stricter Hindi rule beside it. Here rather
    than beside the opening writer because the script checks (`apps/api/agents/
    script_checks`) read it too, and the writer imports those checks."""
    if not language or language.split("-")[0].lower() == "en":
        return None
    plain = re.sub(r"\{\{[^}]*\}\}", " ", text)
    for name in names:
        if name.strip():
            plain = plain.replace(name.strip(), " ")
    if not has_indic_letters(plain) or ENGLISH_RUN.search(plain):
        return f"{where}: write it {OWN_SCRIPT_RULE}"
    return None


#: English function words: any English sentence of a summary's length carries several.
_ENGLISH_WORDS: Final = _Live(lambda: frozenset(_words("spoken_guard._ENGLISH_WORDS")))
#: Telugu and Hindi grammar words as STT and models romanise them. None is an English word,
#: and nouns are left out on purpose: a code-mixed Indian summary is mostly English nouns.
#: The key keeps the name founders' edits were first saved under; Ops > How agents speak reads it.
_ROMANISED_WORDS: Final = _Live(lambda: frozenset(_words("call_language._ROMANISED_WORDS")))


def reads_as_romanised(text: str) -> bool:
    """Is this Latin-letter text an Indian language rather than English?

    A summary has only two scripts to tell it apart by, and a romanised Telugu one ("Customer
    Badangpet lo 5-bedroom house kavali ani, budget 45 lakhs undi ani chepparu", production,
    25 Oct 2026) is all Latin letters. Grammar words decide it: English ones are in every
    English sentence and absent from romanised Telugu or Hindi, whose own grammar words are
    absent from English. Two of theirs outnumbering ours is the call; one stray "kavali"
    quoted inside an English summary is not. Read by the call summaries
    (`workers/call_language`) and by the script check on instruction fields
    (`script_lint.romanised_instruction_problems`).
    """
    if has_indic_letters(text):
        return False
    words = [w.strip(".,;:!?'\"()").casefold() for w in text.split()]
    english = sum(1 for w in words if w in _ENGLISH_WORDS())
    known = _ROMANISED_WORDS()
    romanised = sum(1 for w in words if w in known)
    return romanised >= 2 and romanised > english


def question_end_problem(where: str, text: str) -> str | None:
    """An opening line that does not hand the turn over with a question; None when it does."""
    if text.strip().endswith("?"):
        return None
    return f"{where}: does not end on a question; {QUESTION_END_RULE}"


#: A line that opens with a greeting, with the honorific that may follow it ("నమస్కారం అండి,",
#: "नमस्ते जी,") and the punctuation after it. One pattern for the practice check that a reply
#: greeted a second time (`agents/turn_checks.opened_again`, D-864), the writers' check that an
#: opening said after the agent's introduction does not greet (D-865), and the composer that
#: drops a greeting the introduction already said (`engine.join_first_words`). The greetings
#: and honorifics in Indian letters are the founder's (`call_words.json`).
def _greeting_head() -> str:
    greetings = _extend(
        _say("spoken_guard._GREETING_HEAD.greetings.english"),
        "spoken_guard._GREETING_HEAD.greetings",
    )
    honorifics = _extend(
        _say("spoken_guard._GREETING_HEAD.honorifics.english"),
        "spoken_guard._GREETING_HEAD.honorifics",
    )
    return rf"^\W*(?:{greetings})(?=[\s,.!?।]|$)(?:\s+(?:{honorifics})(?=[\s,.!?।]|$))?[\s,.!?।]*"


_GREETING_HEAD: Final = _LivePattern(_greeting_head, re.IGNORECASE)


def _honorifics() -> str:
    return _extend(
        _say("spoken_guard._GREETING_HEAD.honorifics.english"),
        "spoken_guard._GREETING_HEAD.honorifics",
    )


_HONORIFIC: Final = _LivePattern(lambda: rf"(?:{_honorifics()})(?=[\s,.!?।]|$)", re.IGNORECASE)

#: How many honorifics one spoken line may carry. A Varsha line said అండి four times in two
#: sentences and the founder heard a robot (21 Nov 2026); the guide already says "by situation,
#: not in every sentence", and nothing held a written line to it.
HONORIFICS_PER_LINE: Final = 1


def honorific_count(text: str) -> int:
    """How many honorifics (అండి, గారు, जी, sir...) `text` says as words of their own."""
    return sum(1 for m in _HONORIFIC.finditer(text) if _starts_word(text, m.start()))


#: A Telugu word that already has అండి joined to it, then అండి again as a word of its own:
#: "చేయండి అండి", "నొక్కండి అండి", "సరేనండి అండి". A polite request is the verb with అండి
#: joined (చెప్ప + అండి = చెప్పండి), so the separate one says the same respect twice and the
#: voice reads it apart (founder, 29 Nov 2026). The joined form is a consonant with no vowel
#: sign before ండి; at least one letter before that consonant keeps out a noun that only ends
#: so (బండి, మండి), and a vowel sign before the nasal keeps out వెండి and పిండి.
_JOINED_THEN_ANDI: Final = _LivePattern(lambda: _say("spoken_guard._JOINED_THEN_HONORIFIC"))


def honorific_said_twice(text: str) -> str | None:
    """The first "<word ending in ండి> అండి" in `text`, or None."""
    found = _JOINED_THEN_ANDI.search(text)
    return found.group(0) if found else None


def honorific_once(text: str) -> str:
    """`text` with the separate అండి after a word that already says it (`honorific_said_twice`)
    dropped: "టైప్ చేయండి అండి." -> "టైప్ చేయండి."."""
    return _JOINED_THEN_ANDI.sub(r"\1", text)


#: An honorific where a person's name belongs, with no name: straight after the greeting that
#: opens the line ("Namaskaram garu, ..."). The founder's rule (23 Nov 2026): a written line
#: never holds a title with no name; it says the name field before it or neither. "sir" and
#: "madam" are left out, as they address a person without a name by design, and so is a title
#: opening a line with no greeting, since Hindi opens a reply with "ji" meaning yes.
def _empty_title() -> str:
    greetings = _extend(
        _say("spoken_guard._GREETING_HEAD.greetings.english"),
        "spoken_guard._GREETING_HEAD.greetings",
    )
    titles = _extend(
        _say("spoken_guard._EMPTY_TITLE.titles.english"), "spoken_guard._GREETING_HEAD.honorifics"
    )
    return rf"^(\W*(?:{greetings})(?=[\s,.!?।]))[\s,]*((?:{titles}))(?=[\s,.!?।]|$)[\s,]*"


_EMPTY_TITLE: Final = _LivePattern(_empty_title, re.IGNORECASE)


def empty_title(text: str) -> str | None:
    """The honorific a line says where a name belongs with no name in it, or None."""
    found = _EMPTY_TITLE.search(text.strip())
    return found.group(2) if found else None


def without_empty_title(text: str) -> str:
    """`text` with an `empty_title` honorific taken out, the greeting before it kept."""
    stripped = text.strip()
    found = _EMPTY_TITLE.search(stripped)
    if found is None:
        return text
    head = found.group(1).rstrip()
    rest = stripped[found.end() :]
    return f"{head}, {rest}" if rest else head


def opens_with_greeting(text: str) -> bool:
    return bool(_GREETING_HEAD.search(text))


def without_greeting(text: str) -> str:
    """`text` with a greeting at its start removed, honorific and punctuation too."""
    return _GREETING_HEAD.sub("", text.strip(), count=1).strip()


def names_used(text: str, names: Sequence[str]) -> list[str]:
    """Which of `names` (a business's, an agent's) `text` says, ignoring case."""
    folded = text.casefold()
    return [name.strip() for name in names if name.strip() and name.strip().casefold() in folded]


def introduced_opening_problem(where: str, text: str, *, names: Sequence[str] = ()) -> str | None:
    """What an opening line said right after the agent's own introduction must not do (D-865):
    greet, or say who is calling or from which business. None when it does neither."""
    if opens_with_greeting(text):
        return f"{where}: starts with a greeting; {INTRODUCED_GREETING_RULE}"
    said = names_used(text, names)
    if said:
        quoted = ", ".join(f"“{name}”" for name in said)
        return f"{where}: says {quoted}; {INTRODUCED_NAMES_RULE}"
    return None


def unintroduced_opening_problem(where: str, text: str, *, names: Sequence[str] = ()) -> str | None:
    """What an opening line said FIRST, with no introduction before it, must do (D-865):
    greet, or say one of `names`, so the caller hears who answered. None when it does."""
    if opens_with_greeting(text) or names_used(text, names):
        return None
    return f"{where}: neither greets nor says who is calling; {UNINTRODUCED_RULE}"


def english_problem(where: str, text: str) -> str | None:
    """A problem for an instruction field written in an Indic script; None when it is not."""
    if not has_indic_letters(text):
        return None
    return (
        f"{where}: write this instruction in plain English; only the lines the agent says are "
        "in the call language"
    )


# --- markdown and web addresses in a spoken line ------------------------------------------
# The voice reads every character it is given: "**Sign In**" is heard as "star star Sign In
# star star" and "https://" as "h t t p s colon slash slash" (developers.deepgram.com/docs/
# prompting-voice-agents and assemblyai.com/docs/voice-agents/voice-agent-api/prompting-guide,
# both read 30 Nov 2026: no markdown; a web address without its protocol). A writer model
# still returns chat formatting (29 Nov 2026: an action line held
# "[www.example.com](https://www.example.com)"), so a written line is cleaned by code
# (`said_as_read`) and a line nobody cleaned is named (`markdown_in`).

#: A markdown link, its label and its target.
_MD_LINK: Final = re.compile(r"\[([^\[\]\n]{1,200})\]\(([^()\s]{1,500})\)")
#: Bold or italic markers around words, and inline code.
_MD_EMPHASIS: Final = re.compile(
    r"(\*\*|__)(?=\S)(.+?)(?<=\S)\1|(?<![\w*])\*(?=\S)([^*\n]+?)(?<=\S)\*(?!\w)"
)
_MD_CODE: Final = re.compile(r"`+([^`\n]*)`+")
#: A heading mark or a list bullet opening a line.
_MD_LINE_MARK: Final = re.compile(r"(?m)^[ \t]*(?:#{1,6}[ \t]+|[-*+\N{BULLET}][ \t]+)")
#: A web address as a browser writes it: a scheme, or "www." before the host.
_WEB_PREFIX: Final = re.compile(r"\b(?:https?://)(?:www\.)?|\bwww\.", re.IGNORECASE)
#: What is left of a written web address once its scheme and "www." go: the host and path,
#: whose trailing slash nobody says.
_WEB_TAIL: Final = re.compile(r"(\.[A-Za-z]{2,24}(?:/[\w.~-]+)*)/(?=[\s,.!?;:)*_`]|$)")


def _said_address(text: str) -> str:
    return _WEB_TAIL.sub(r"\1", _WEB_PREFIX.sub("", text))


def _link_said(found: re.Match[str]) -> str:
    """A link said by its label; a label that is itself an address, by that address."""
    label = found.group(1).strip()
    return _said_address(label) if label else _said_address(found.group(2))


def _emphasis_said(found: re.Match[str]) -> str:
    return found.group(2) if found.group(2) is not None else found.group(3)


def said_as_read(text: str) -> str:
    """`text` as the voice should be handed it: a markdown link as its label, bold, italic
    and code marks, heading marks and bullets dropped, and a web address without "https://"
    or "www." ("www.example.com/" is said "example.com"), and a word glossed again in
    brackets said once (`spoken_marks.without_glosses`). Words are never changed, only the
    marks around them and a repeat, so a line with none comes back as it was."""
    out = _MD_LINK.sub(_link_said, text)
    out = _MD_CODE.sub(r"\1", out)
    for _ in range(2):
        # Twice: bold inside italic ("***word***") leaves one pair after the first pass.
        out = _MD_EMPHASIS.sub(_emphasis_said, out)
    out = _MD_LINE_MARK.sub("", out)
    out = without_glosses(_said_address(out))
    return out if out != text else text


def markdown_in(text: str) -> str | None:
    """The first piece of `text` the voice would read out as formatting: a markdown link,
    bold, italic or code marks, a heading mark or a bullet, or a web address written with
    "https://" or "www."; None for a line with none."""
    for pattern in (_MD_LINK, _MD_CODE, _MD_EMPHASIS, _MD_LINE_MARK, _WEB_PREFIX):
        found = pattern.search(text)
        if found is not None and found.group(0).strip():
            return found.group(0).strip()
    return None


MARKDOWN_RULE: Final = (
    "no markdown: no links, asterisks, backticks, headings or bullets; a web address as it "
    "is read, with no www or https"
)


def markdown_problem(where: str, text: str) -> str | None:
    """A problem naming the formatting in a line the agent says, for a repair; None when the
    line has none."""
    found = markdown_in(text)
    if found is None:
        return None
    said = said_as_read(found).strip() or "the words alone"
    return (
        f'{where}: has "{found[:80]}", which the voice reads out mark by mark; say it as it '
        f'is read ("{said[:80]}"): {MARKDOWN_RULE}.'
    )


#: The brackets rule, in the words the in-call rule and the writer's repair both use.
BRACKETS_RULE: Final = "nothing in brackets: say each word once, in the call's letters"


def brackets_problem(where: str, text: str) -> str | None:
    """A problem naming the bracketed piece in a line the agent says (D-1088); None when the
    line has none. The voice reads the words inside too, so a gloss is said twice."""
    found = bracket_in(text)
    if found is None:
        return None
    return f'{where}: has "{found[:80]}", which the voice reads out; {BRACKETS_RULE}.'


Side = Literal["agent", "caller"]


def generation_guidance(
    tag: str | None, business_type: str | None = None, *, side: Side = "agent"
) -> str:
    """How the call language is spoken, for a model that writes lines in it: the agent's side
    (the script writer, the business copy) or the caller's (the practice-caller writer).
    Empty for a language with no style row."""
    if side == "caller":
        return caller_guidance(tag, business_type)
    # A founder-approved language pack (D-830) is the one statement of how the language is
    # spoken, so the agent-side writers follow it once it ships, in the form the live prompt
    # carries. Until a pack is approved, `shipped_pack_choice` is None and writers keep the
    # register guidance.
    choice = shipped_pack_choice(tag)
    if tag is not None and choice is not None:
        lines = pack_lines(tag, choice)
        if lines:
            return "\n".join([*lines, pack_facts_rule(tag, choice), SPOKEN_LINE_RULES])
    guide = writer_guidance(tag, business_type)
    # Empty stays empty: a writer with no guide falls back to the register it has.
    return f"{guide}\n{SPOKEN_LINE_RULES}" if guide else ""


__all__ = [
    "BRACKETS_RULE",
    "ENGLISH_RUN",
    "HONORIFICS_PER_LINE",
    "INTRODUCED_GREETING_RULE",
    "INTRODUCED_NAMES_RULE",
    "MARKDOWN_RULE",
    "OWN_LETTERS_RULE",
    "OWN_LETTER_LANGUAGES",
    "OWN_SCRIPT_RULE",
    "QUESTION_END_RULE",
    "SPOKEN_LINE_RULES",
    "TEXTBOOK_RULE",
    "UNINTRODUCED_RULE",
    "WRITTEN_FORM_RULE",
    "Side",
    "brackets_problem",
    "empty_title",
    "english_problem",
    "generation_guidance",
    "has_indic_letters",
    "honorific_count",
    "honorific_once",
    "honorific_said_twice",
    "introduced_opening_problem",
    "latin_word_problem",
    "latin_words",
    "markdown_in",
    "markdown_problem",
    "names_used",
    "opens_with_greeting",
    "own_script_problem",
    "question_end_problem",
    "reads_as_romanised",
    "said_as_read",
    "textbook_note",
    "textbook_problem",
    "textbook_words",
    "unintroduced_opening_problem",
    "without_empty_title",
    "without_greeting",
]
