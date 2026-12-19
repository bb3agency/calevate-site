"""What one line the agent says does: gives the caller something to do, asks them to say when it
is done, opens or ends like the lines before it, promises or names something.

The script checks (`apps/api/agents/script_lint`) read a written line with these, the turn checks
(`whyb_shared.turn_checks`) a spoken one, and our call loop a sentence about to be spoken, so the
three never disagree about what a line does. Here because the loop may not import the API. The word
lists keep the `script_lint.` keys they are saved under on Ops > Call words."""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Final, Protocol

from whyb_shared.call_words import Live as _Live
from whyb_shared.call_words import LivePattern as _LivePattern
from whyb_shared.call_words import extend as _extend
from whyb_shared.call_words import say as _say_entry
from whyb_shared.call_words import table
from whyb_shared.spoken_guard import has_indic_letters


class CanDo(Protocol):
    """What an agent can do on a call, as far as a promise is judged by it
    (`script_lint.CapabilityManifest`)."""

    @property
    def booking_tool(self) -> bool: ...

    @property
    def whatsapp(self) -> bool: ...

    @property
    def call_backs(self) -> bool: ...

    @property
    def hand_over(self) -> bool: ...


#: A sentence that makes an action depend on what the agent can do; the platform decides.
_CONDITIONAL: Final = _LivePattern(lambda: _say_entry("script_lint._CONDITIONAL"), re.IGNORECASE)
#: A clause that says the action will NOT happen ("I can't connect you now") promises nothing.
#: The romanised Telugu forms are the negative verb endings ("pampinchalemu", "cheyalenu").
#: Every word list below is the founder's (`call_words.json`): the English of one that also
#: reads the call languages is its own entry, `<name>.english`, so emptying either leaves the
#: other listening.
_NEGATED: Final = _LivePattern(
    lambda: _extend(_say_entry("script_lint._NEGATED.english"), "script_lint._NEGATED"),
    re.IGNORECASE,
)
#: Where one clause ends and the next begins. A negation is read only in the promise's own
#: clause, so "ఇబ్బంది లేదు, WhatsApp lo pampistanu" ("no problem, I'll send it") still
#: promises the send.
_CLAUSE_BREAK: Final = _LivePattern(
    lambda: (
        r"\s*[,;:\N{EN DASH}\N{EM DASH}]\s*|\s+(?:"
        + _extend(_say_entry("script_lint._CLAUSE_BREAK.english"), "script_lint._CLAUSE_BREAK")
        + r")\s+"
    ),
    re.IGNORECASE,
)
_WHATSAPP: Final = _LivePattern(
    lambda: _extend(_say_entry("script_lint._WHATSAPP.english"), "script_lint._WHATSAPP"),
    re.IGNORECASE,
)
#: Each verb also in the Latin-letter Telugu and Hindi that scripts are written in as often as
#: the native scripts ("WhatsApp lo pampistanu", "bhej dunga").
_SENDS: Final = _LivePattern(
    lambda: _extend(_say_entry("script_lint._SENDS.english"), "script_lint._SENDS"), re.IGNORECASE
)
_SMS: Final = _LivePattern(
    lambda: _extend(_say_entry("script_lint._SMS.english"), "script_lint._SMS"), re.IGNORECASE
)
_CALL_BACK: Final = _LivePattern(
    lambda: _extend(_say_entry("script_lint._CALL_BACK.english"), "script_lint._CALL_BACK"),
    re.IGNORECASE,
)
_BOOKS: Final = _LivePattern(
    lambda: _extend(_say_entry("script_lint._BOOKS.english"), "script_lint._BOOKS"),
    re.IGNORECASE,
)
_HANDS_OVER: Final = _LivePattern(
    lambda: _extend(_say_entry("script_lint._HANDS_OVER.english"), "script_lint._HANDS_OVER"),
    re.IGNORECASE,
)


def offers_call_back(text: str) -> bool:
    """Whether `text` offers a call back in a clause that does not say it will not happen,
    in English or the founder's Indian-language words (`call_words.json`). Unlike
    `unbacked_promise`, a condition does not excuse it: "if you still cannot, we will call you
    back" is the offer itself."""
    return any(
        _CALL_BACK.search(clause) and not _NEGATED.search(clause)
        for sentence in re.split(r"(?<=[.?!।])\s+", text)
        for clause in _CLAUSE_BREAK.split(sentence)
        if clause
    )


def unbacked_promise(text: str, manifest: CanDo) -> str | None:
    """What `text` promises that `manifest` says this agent cannot do, or None."""
    for sentence in re.split(r"(?<=[.?!।])\s+", text):
        # A condition qualifies the whole sentence ("only if you can, offer a call back").
        if _CONDITIONAL.search(sentence):
            continue
        clauses = [c for c in _CLAUSE_BREAK.split(sentence) if c]

        def promised(verb: _LivePattern, clauses: list[str] = clauses) -> bool:
            """The verb in a clause that does not itself say it will not happen."""
            return any(verb.search(c) and not _NEGATED.search(c) for c in clauses)

        # No manifest backs an SMS: the platform sends none, its messaging is WhatsApp only
        # (D-700, docs/FOLLOW-UPS.md). Read in the verb's own clause, so "can't send it on
        # WhatsApp, but I'll share it by SMS" is the SMS promise it is.
        if any(_SMS.search(c) and _SENDS.search(c) and not _NEGATED.search(c) for c in clauses):
            return "an SMS, and this platform sends no SMS"
        # The channel may sit in another clause than the verb ("I'll send the brochure and
        # the location on WhatsApp"), so it is looked for in the whole sentence.
        if not manifest.whatsapp and _WHATSAPP.search(sentence) and promised(_SENDS):
            return "a WhatsApp message, and this agent has no WhatsApp action"
        if not manifest.call_backs and promised(_CALL_BACK):
            return "a call back, and this account cannot keep one yet"
        if not manifest.booking_tool and promised(_BOOKS):
            return "to book or confirm a time, and this agent has no calendar"
        if not manifest.hand_over and promised(_HANDS_OVER):
            return "to put the caller through to a person, and hand-over is off"
    return None


@dataclass(frozen=True, slots=True)
class _Thing:
    """A thing a line may name only where the owner's text does (`unbacked_thing`): how a line
    names it, and the other words in the owner's text that already cover it."""

    name: str
    said: re.Pattern[str]
    backed_by: re.Pattern[str]


def _things() -> tuple[_Thing, ...]:
    def joined(words: Sequence[str]) -> re.Pattern[str]:
        return re.compile("|".join(words) or _NEVER_MATCH, re.IGNORECASE)

    return tuple(
        _Thing(name, joined(row["said"]), joined([*row["said"], *row["backed_by"]]))
        for name, row in table("script_lint._GROUNDED_THINGS").items()
    )


_NEVER_MATCH: Final = "(?!)"
#: The founder's rows (`call_words.json`): words of every language, none in code.
_GROUNDED_THINGS: Final = _Live(_things)


def unbacked_thing(
    text: str, grounding: str, *, names: Iterable[str] = ()
) -> tuple[str, str] | None:
    """(what, the words naming it) for the first thing `text` names that nothing in
    `grounding` covers, or None. A sign-in credential, a fee, a branch or a document is a fact
    about the business that a writer fills in from habit: a Telugu app-onboarding draft of 29
    Nov 2026 told the caller to "enter the password on the screen" for an app whose facts,
    request and previous script all sign in by mobile number and OTP. Word overlap with
    `unsupported_answer` could not see it: "screen" and "enter" were in the facts. The
    business's and agent's names are read out first, so a business called "Pin Point" names
    no PIN, and a sentence that says no to the thing (`_NEGATED`) is a guard, not a claim."""
    said = text
    for name in names:
        if name.strip():
            said = re.sub(re.escape(name.strip()), " ", said, flags=re.IGNORECASE)
    for sentence in _THING_SENTENCE.split(said):
        # "Never ask for a PIN or password" claims nothing about the business: it guards.
        if _NEGATED.search(sentence):
            continue
        for thing in _GROUNDED_THINGS():
            found = thing.said.search(sentence)
            if found is not None and thing.backed_by.search(grounding) is None:
                return thing.name, found.group(0)
    return None


#: Where one claim ends and the next begins, for reading each one's negation apart.
_THING_SENTENCE: Final = re.compile(rf"[.?!;\n{chr(0x0964)}]+")
#: A label quoted as the person sees it on their screen ("Add to Home screen"): it is read in
#: the letters it is written on the screen in, so a line in the call's own letters may hold
#: it (`own_script_line_problems`). Double and curly quotes only: a plain apostrophe is part
#: of a word. At most five words, so a quoted sentence is still a sentence.
_QUOTED_LABEL: Final = re.compile(
    r"[\"\N{LEFT DOUBLE QUOTATION MARK}\N{RIGHT DOUBLE QUOTATION MARK}]"
    r"([^\"\N{LEFT DOUBLE QUOTATION MARK}\N{RIGHT DOUBLE QUOTATION MARK}\n]{1,40})"
    r"[\"\N{LEFT DOUBLE QUOTATION MARK}\N{RIGHT DOUBLE QUOTATION MARK}]"
    r"|\N{LEFT SINGLE QUOTATION MARK}([^\N{RIGHT SINGLE QUOTATION MARK}\n]{1,40})"
    r"\N{RIGHT SINGLE QUOTATION MARK}"
)


def screen_labels(text: str) -> tuple[str, ...]:
    """The on-screen labels `text` quotes (`_QUOTED_LABEL`), each at most five words."""
    found = (m.group(1) or m.group(2) for m in _QUOTED_LABEL.finditer(text))
    return tuple(label.strip() for label in found if label.strip() and len(label.split()) <= 5)


_SENTENCE: Final = re.compile(r"[^.?!\uff1f\u0964]+[.?!\uff1f\u0964]?")
#: A numbered list ("1. open the app 2. tap ...") inside one step's instruction.
_NUMBERED_ITEM: Final = re.compile(r"(?:^|\s)(?:\d{1,2}[.)]|step \d{1,2}\b)", re.IGNORECASE)
#: What a caller does on their own phone. Counted rather than "then": the agent's own sequence
#: ("read back the time, then close") is one turn of its own and is right as it is.
_CALLER_ACTION: Final = _LivePattern(
    lambda: _say_entry("script_lint._EN_CALLER_ACTION"), re.IGNORECASE
)
#: The same actions in any language a spoken line is written in: the Indian-language verbs
#: are the founder's (`call_words.json`), matched inside a word, since both scripts join
#: endings to the verb ("నొక్కండి", "నొక్కితే").
_SPOKEN_ACTION: Final = _LivePattern(
    lambda: _extend(_say_entry("script_lint._EN_CALLER_ACTION"), "script_lint._CALLER_ACTION"),
    re.IGNORECASE,
)


def names_caller_action(text: str) -> bool:
    """Whether `text` names something the person does on their phone, in any call language
    the action words cover (`call_rules.task_first_problem`)."""
    return _SPOKEN_ACTION.search(text) is not None


#: "Once it opens", "after that": said before an action, it hands over the next step before
#: the person has done the one it waits on.
_AFTER_CLAUSE: Final = _LivePattern(
    lambda: _extend(
        _say_entry("script_lint._AFTER_CLAUSE.english"),
        "script_lint._AFTER_CLAUSE",
    ),
    re.IGNORECASE,
)


def stacked_actions(text: str) -> bool:
    """Whether one instruction gives the caller several things to do on their phone at once:
    a numbered list, or two or more of those actions."""
    return len(_NUMBERED_ITEM.findall(text)) >= 2 or len(_CALLER_ACTION.findall(text)) >= 2


#: An English instruction's own verb, said where an instruction starts: wider than
#: `_CALLER_ACTION`, because it is read only at the start of a clause, so a label ("tap
#: Save", "the Add Farm button") is never counted as a second action.
_STEP_VERB: Final = _LivePattern(lambda: _say_entry("script_lint._STEP_VERB"), re.IGNORECASE)
#: Where one English instruction joins another inside a sentence.
_STEP_JOIN: Final = re.compile(r",|\band then\b|\bthen\b|\band\b", re.IGNORECASE)
#: One verb given two boxes or choices ("enter the amount and the farm", "select the farm
#: and the crop"): two things to fill in, said as one.
_TWO_FIELDS: Final = _LivePattern(lambda: _say_entry("script_lint._TWO_FIELDS.english"), re.I)


def english_steps(text: str) -> int:
    """How many things an English line tells the person to do: each clause that opens with
    an instruction's verb, and two for one verb given two boxes or choices. The 27 Nov 2026
    script's small steps read "Enter the expense amount and pick your farm" and "Enter the
    sale amount and save the entry", and the call said each as one turn; `_CALLER_ACTION`
    had neither "pick" nor "save"."""
    count = 0
    for sentence in _LINE_CLAUSE_END.split(text):
        if _TWO_FIELDS.match(_LEAD_IN.sub("", sentence.strip())):
            count += 2
            continue
        count += sum(
            1
            for part in _STEP_JOIN.split(sentence)
            if _STEP_VERB.match(_LEAD_IN.sub("", part.strip()))
        )
    return count


#: One verb given two boxes in a call language ("enter the name and the acres"), the
#: spoken twin of `_TWO_FIELDS`: the founder's words (`call_words.json`), "(?!)" when empty.
_TWO_FIELDS_SPOKEN: Final = _LivePattern(lambda: _extend("(?!)", "script_lint._TWO_FIELDS"))
#: A name in quotes, straight or curly (code points, so no look-alike sits in the source). The
#: opening quote follows no letter, so the apostrophe of "don't" never opens one.
_QUOTE_CHARS: Final = "\"'" + "".join(map(chr, (0x2018, 0x2019, 0x201C, 0x201D)))
_SAID_LABEL: Final = re.compile(
    f"(?<![^\\W_])[{_QUOTE_CHARS}][^{_QUOTE_CHARS}\\n]{{1,60}}[{_QUOTE_CHARS}](?![^\\W_])"
)


def _labels_dropped(text: str) -> str:
    """`text` with its quoted screen names left out when it is written in an Indian script.

    There the action is the language's own verb, and an English word in quotes is what the
    screen shows: "press on 'Select Language'" said in Telugu (29 Nov 2026) is one tap, not a
    select and a tap. An English line keeps its quotes, where "Tap 'Open', then
    'Install'" gives its second action by the label alone."""
    return _SAID_LABEL.sub(" ", text) if has_indic_letters(text) else text


#: A short name before a colon that opens a line ("Sign in: tap the app's icon"): what
#: the action is for, as an owner heads a sub-step, not a second action. Read as one, the
#: owner's sign-in action was "two things to do" that no repair could split.
_ACTION_NAME: Final = re.compile(r"^\s*[A-Za-z][\w'-]*(?:\s+[\w'-]+){0,2}\s*:\s+(?=\S)")


def stacked_line(text: str) -> bool:
    """Whether a line the agent says gives the person more than one thing to do in one turn,
    in any language: two actions, or one said after "once it opens" (the step before it, not
    yet done). The 26 Nov 2026 call said "once it opens, press Add to Home screen, the icon
    comes on your home screen; tell me when it does" as one turn. Phone-support practice is
    one action, then the person's word that it is done (speakshark.com/blog/english-it-
    support-customer-calls, read 5 Nov 2026, cited at `call_rules.SCRIPT_FLOW_RULE`).
    Not for instructions, where "once they say it is open, have them tap" is how a step
    waits (`stacked_actions`). A closing request to be told ("tell me once it is open") is
    `asks_when_done`'s and is not read for actions."""
    tail = asks_when_done(text)
    if tail is not None and tail in text:
        # Only the request itself is cut: a Telugu line often joins the actions and the
        # request in one sentence ("ఓపెన్ చేసి సెర్చ్ చేయండి, అయ్యాక నాకు చెప్తారా?", 26 Nov 2026).
        asked = _ASKS_WHEN_DONE.search(tail)
        text = text[: text.rfind(tail) + (asked.start() if asked else 0)]
    text = _ACTION_NAME.sub("", _labels_dropped(text), count=1)
    if stacked_actions(text) or english_steps(text) >= 2 or _TWO_FIELDS_SPOKEN.search(text):
        return True
    actions = list(_SPOKEN_ACTION.finditer(text))
    if len(actions) >= 2:
        return True
    after = _AFTER_CLAUSE.search(text)
    return bool(actions) and after is not None and after.start() < actions[0].start()


#: Asking the person to say when a step is done ("tell me once it opens", "అది ఓపెన్ అయ్యాక
#: నాకు చెప్పండి").
_ASKS_WHEN_DONE: Final = _LivePattern(
    lambda: _extend(
        _say_entry("script_lint._ASKS_WHEN_DONE.english"),
        "script_lint._ASKS_WHEN_DONE",
    ),
    re.IGNORECASE,
)


def asks_when_done(text: str) -> str | None:
    """The last sentence of `text` when it asks the person to say once a step is done, else
    None. The person says so on their own, as anyone does when helped on the phone; a line
    that asks it makes the agent end every turn with the same request, which the founder
    heard on the 26 Nov 2026 call ("no human talks like this"). The script checks and the
    call review (`turn_checks`) read it by this one rule."""
    parts = [part.strip() for part in _SENTENCE.findall(" ".join(text.split())) if part.strip()]
    if not parts:
        return None
    return parts[-1] if _ASKS_WHEN_DONE.search(parts[-1]) else None


#: Words that may come before an English instruction's verb ("Now tap ...", "OK, please open").
_LEAD_IN: Final = _LivePattern(lambda: _say_entry("script_lint._LEAD_IN"), re.IGNORECASE)


def tells_caller_to_act(clause: str) -> bool:
    """Whether an English clause tells the caller to do something on their phone: it opens,
    after a lead-in word, with one of the caller's actions ("Now tap the menu"). "I'll open
    your form" and "you opened it" are not instructions. English only: an Indian language's
    instruction is not read by words (`turn_checks.asks_done_too_soon`)."""
    return bool(_CALLER_ACTION.match(_LEAD_IN.sub("", clause.strip())))


#: Where a spoken line's clauses end, for reading it one instruction at a time.
_LINE_CLAUSE_END: Final = re.compile(r"[.!?;\n]+")
#: Punctuation stripped from a word's ends: ASCII, the danda, curly quotes and dashes.
_TOKEN_EDGE: Final = (
    ".,!?;:\"'()\N{DEVANAGARI DANDA}\N{LEFT SINGLE QUOTATION MARK}"
    "\N{RIGHT SINGLE QUOTATION MARK}\N{LEFT DOUBLE QUOTATION MARK}"
    "\N{RIGHT DOUBLE QUOTATION MARK}\N{EN DASH}\N{EM DASH}-"
)
#: The words before a line's first mark that count as how it opens: a short reaction. Three,
#: so "చాలా మంచిది అండి" (very good + the polite tag) is one, as it was on the 26 Nov 2026 call.
_OPENER_MAX_WORDS: Final = 3
#: The full-width comma and question mark are escapes (RUF001).
_FIRST_MARK: Final = re.compile("[,.!?;:\\u0964\\uff0c\\uff1f]")


def line_opener(text: str) -> str | None:
    """The short lead before a line's first mark ("సరే అండి" of "సరే అండి, ఏ ఏరియా?"), lower
    case, or None when the line has no mark or leads with more than a few words. The script
    checks and the call review (`turn_checks.opener`) read openers by this one rule."""
    head = _FIRST_MARK.split(" ".join(text.split()), maxsplit=1)
    if len(head) < 2:
        return None
    words = [word for token in head[0].split() if (word := token.strip(_TOKEN_EDGE).casefold())]
    return " ".join(words) if 0 < len(words) <= _OPENER_MAX_WORDS else None


#: The words at a line's end that count as its closing tag ("... నాకు చెప్తారా?", "tell me").
#: Two, because the tag the 26 Nov 2026 call ended every reply with was two words long and
#: the word before it changed with the step.
_ENDING_WORDS: Final = 2
#: A line shorter than this has no tag apart from its point.
_ENDING_MIN_LINE_WORDS: Final = 5


def line_ending(text: str, words: int = _ENDING_WORDS, *, plain: bool = False) -> str | None:
    """The last `words` words of `text`, lower case, or None for a line too short to have a
    closing tag apart from its point. The script checks and the call review (`turn_checks`)
    read endings by this one rule.

    `plain`: a last word that only ends the sentence in the language's grammar is not read
    (`_PLAIN_ENDING`), for the script's lines. The call review keeps it: on a real call the
    same request ending every reply was heard as a fault (27 Nov 2026), and a script's lines
    are only examples the model varies."""
    said = [
        word
        for token in re.sub(r"\{\{[^}]*\}\}", " ", text).split()
        if (word := token.strip(_TOKEN_EDGE).casefold())
    ]
    if len(said) < _ENDING_MIN_LINE_WORDS:
        return None
    # A plain verb ending is how the language ends a sentence, not a tag the agent copies:
    # every Telugu request ends in its polite imperative ("press", "do" with -andi), so
    # reading it as the ending found eleven "same ending" lines in one script (28 Nov 2026)
    # that differed in everything but grammar. The tag, if any, is the words before it.
    if plain and _PLAIN_ENDING.fullmatch(said[-1]):
        said = said[:-1]
    return " ".join(said[-words:])


#: A word that only inflects a verb to end a sentence (`line_ending`): the call languages'
#: own forms are the founder's (`call_words.json`); English has none to strip.
_PLAIN_ENDING: Final = _LivePattern(lambda: _extend("(?!)", "script_lint._PLAIN_ENDINGS"))

__all__ = [
    "CanDo",
    "asks_when_done",
    "english_steps",
    "line_ending",
    "line_opener",
    "names_caller_action",
    "offers_call_back",
    "screen_labels",
    "stacked_actions",
    "stacked_line",
    "tells_caller_to_act",
    "unbacked_promise",
    "unbacked_thing",
]
