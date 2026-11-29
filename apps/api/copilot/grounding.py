"""Every number Pip states must be one this conversation actually showed it (D-1075).

Pip's answers about a business are counts, rupees, durations and dates, and the failure
that matters most is a plausible figure no lookup returned: a "12 hot leads" when the read
said 9, a total the model added up wrong, a rate it rounded. The prompt already says to
look numbers up and never guess; a prompt is not where a guarantee lives
(`service.validate_fill` makes the same argument for fills). This module is the check.

HOW IT DECIDES. The answer's numerals are compared with every numeral in what the model was
shown this run: the person's message, the SCREEN STATE and LIVE BUSINESS STATE blocks,
earlier turns, its own tool arguments and every tool result. The platform rules (the system
message) are left out: a number there is ours, not the account's. A numeral in the answer
that appears nowhere in that corpus is ungrounded. This is the regex-and-lookup validator
production write-ups describe ("every number in the response must trace back to the
structured tool output"), and its known limits are theirs: a number written as a word is
not checked, and a real number attached to the wrong thing passes. It catches the invented
and the computed figure, which is the class the accuracy target names.

WHAT IT FORGIVES, because each is a reformatting rather than a new figure: digit grouping
(1,20,000 and 120000), trailing decimal zeros (Rs 1250.00 and Rs 1250), Indian-script
digits, a date's parts read separately (2026-11-29 and "29 November"), a clock time read as
12-hour or 24-hour (23:00 and "11 pm"), list numbering at the start of a line, and numbers
below `SMALLEST_CHECKED`, which are mostly ordinals and counts a person can see in a short
list and appear somewhere in almost any corpus anyway.

WHAT HAPPENS ON A MISS is the loop's business (`service._run_tool_loop`): the answer is held,
the model is told which figures it could not trace and asked once to answer again; a second
miss is shown with `UNCHECKED_NUMBERS_LINE` under it, because withholding an answer that
may be right over a reformatting this module does not know would be worse than saying
plainly that one figure was not checked.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from decimal import Decimal, InvalidOperation
from typing import Any, Final

#: Numbers below this are not checked: single digits are list positions, ordinals and the
#: count of a list the person is looking at, and they occur in nearly every corpus.
SMALLEST_CHECKED: Final = 10

#: A numeral: digits with optional thousands or lakh grouping, then an optional decimal
#: part. Not preceded by a letter, digit or point, so an id fragment such as `K12` or the
#: tail of `v1.2.3` is not read as a figure. `\d` is Unicode-aware, so Telugu and
#: Devanagari digits are numerals too.
_NUMERAL: Final = re.compile(r"(?<![\w.])(\d{1,3}(?:,\d{2,3})+|\d+)(?:\.(\d+))?")

#: A numbered list item at the start of a line ("1. ", "12) "): a position, not a figure.
_LIST_MARKER: Final = re.compile(r"(?m)^\s*\d{1,3}[.)]\s")

#: A clock time, 24-hour ("23:00") or 12-hour ("11 pm", "11:30pm").
_CLOCK_24: Final = re.compile(r"(?<!\d)([01]?\d|2[0-3]):[0-5]\d(?!\d)")
_CLOCK_12: Final = re.compile(r"(?<!\d)(1[0-2]|0?[1-9])(?::[0-5]\d)?\s?([ap])\.?m\b", re.I)

#: How many untraced figures the note names. A list of twenty numbers is not a sentence.
_MAX_NAMED: Final = 5

UNCHECKED_NUMBERS_LINE: Final = "\n\nI could not match every number above to your records."


def _digits(raw: str) -> str:
    """`raw` with any script's decimal digits as ASCII, grouping commas removed."""
    return "".join(
        str(unicodedata.decimal(char)) if char.isdigit() else char for char in raw if char != ","
    )


def _value(whole: str, fraction: str | None) -> Decimal | None:
    try:
        return Decimal(_digits(whole) + ("." + _digits(fraction) if fraction else ""))
    except InvalidOperation:
        return None


def _key(number: Decimal) -> str:
    """One spelling per value: `1250.00`, `1250` and `1,250` are the same key."""
    if number == number.to_integral():
        return str(int(number))
    return format(number.normalize(), "f")


def numbers_in(text: str) -> list[Decimal]:
    """Every numeral in `text`, list markers excepted, in reading order."""
    body = _LIST_MARKER.sub(" ", text)
    found: list[Decimal] = []
    for match in _NUMERAL.finditer(body):
        number = _value(match.group(1), match.group(2))
        if number is not None:
            found.append(number)
    return found


def _clock_equivalents(text: str) -> set[str]:
    """The other spelling of every clock time in `text`: 23 for "11 pm", 11 for "23:00"."""
    keys: set[str] = set()
    for match in _CLOCK_24.finditer(text):
        hour = int(_digits(match.group(1)))
        if hour > 12:
            keys.add(str(hour - 12))
        if hour == 0:
            keys.add("12")
    for match in _CLOCK_12.finditer(text):
        hour = int(_digits(match.group(1)))
        if match.group(2).lower() == "p" and hour < 12:
            keys.add(str(hour + 12))
        if match.group(2).lower() == "a" and hour == 12:
            keys.add("0")
    return keys


def grounding_keys(corpus: Iterable[str]) -> frozenset[str]:
    """Every figure the corpus shows, in `_key` spelling, clock equivalents included."""
    keys: set[str] = set()
    for text in corpus:
        keys.update(_key(number) for number in numbers_in(text))
        keys.update(_clock_equivalents(text))
    return frozenset(keys)


def ungrounded_numbers(answer: str, keys: frozenset[str]) -> tuple[str, ...]:
    """The figures in `answer` that `keys` does not hold, each once, in reading order.

    A clock time needs nothing extra here: `grounding_keys` already put both readings of
    every corpus time into `keys`, so "11 pm" against "23:00" (or the reverse) matches."""
    missing: dict[str, None] = {}
    for number in numbers_in(answer):
        if abs(number) < SMALLEST_CHECKED:
            continue
        key = _key(number)
        if key not in keys:
            missing[key] = None
    return tuple(missing)


def _content_texts(content: Any) -> list[str]:
    if isinstance(content, str):
        return [content]
    if isinstance(content, Sequence):
        return [
            str(part.get("text") or "")
            for part in content
            if isinstance(part, Mapping) and part.get("type") == "text"
        ]
    return []


def corpus_of(messages: Sequence[Mapping[str, Any]], *, run_starts_at: int = 0) -> list[str]:
    """What the model was shown, without the platform rules: every message's text and every
    tool call's arguments.

    Of this run's own messages (from `run_starts_at` on) only tool results count: the
    model's prose and our notes to it are not evidence, or an answer sent back for an
    untraced figure would ground that figure on the retry, through itself or through the
    note naming it. Earlier answers in the conversation's history stay in, because a
    person's follow-up builds on them and their figures were checked when they were given."""
    texts: list[str] = []
    for index, message in enumerate(messages):
        if message.get("role") == "system":
            continue
        if index < run_starts_at or message.get("role") == "tool":
            texts.extend(_content_texts(message.get("content")))
        for call in message.get("tool_calls") or ():
            function = call.get("function") if isinstance(call, Mapping) else None
            if isinstance(function, Mapping):
                texts.append(str(function.get("arguments") or ""))
    return texts


def number_check_note(missing: Sequence[str]) -> str:
    """What the model is told when its answer gave figures nothing in the conversation shows."""
    named = ", ".join(missing[:_MAX_NAMED])
    return (
        f"Your answer gives {named}, and no lookup, screen or message in this conversation "
        "shows that number. Nothing was shown to the person. Answer again: give every "
        "number exactly as a lookup returned it, never rounded, added up or worked out. "
        "Look up a number you have not looked up; if no lookup has it, say you do not know."
    )


__all__ = [
    "SMALLEST_CHECKED",
    "UNCHECKED_NUMBERS_LINE",
    "corpus_of",
    "grounding_keys",
    "number_check_note",
    "numbers_in",
    "ungrounded_numbers",
]
