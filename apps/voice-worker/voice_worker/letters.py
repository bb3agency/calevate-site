"""Which of an agent's languages a line is in, and which of its lines suit the caller, read from
the letters they are written in."""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from functools import cache
from typing import Final

from calevate_shared.languages import LANGUAGES

_LATIN: Final = "Latn"
#: A Telugu call has English words and whole short answers in English letters ("OK", "Main Road").
#: Only a longer sentence with no other letters is English.
_ENGLISH_WORDS: Final = 4


@cache
def _script(tag: str) -> str:
    base = tag.split("-")[0].lower()
    for row in LANGUAGES.values():
        if row.bcp47.split("-")[0].lower() == base:
            return row.script.iso15924
    return _LATIN


@cache
def _blocks() -> tuple[tuple[str, int, int], ...]:
    scripts = {row.script for row in LANGUAGES.values()}
    return tuple((s.iso15924, *s.block) for s in scripts if s.block is not None)


def script_of(text: str) -> str:
    """The script most of an Indian-language line is in. English letters count only when there
    are no others: every one of these languages is spoken with English words."""
    seen: Counter[str] = Counter()
    latin = False
    for ch in text:
        if ch.isascii():
            latin |= ch.isalpha()
            continue
        at = ord(ch)
        for script, first, last in _blocks():
            if first <= at <= last:
                seen[script] += 1
                break
    if seen:
        return seen.most_common(1)[0][0]
    return _LATIN if latin else ""


def language_of(text: str, language: str, others: Sequence[str]) -> str:
    """The one of the agent's languages `text` is written in; `language` when it may be it."""
    script = script_of(text)
    if not others or not script or script == _script(language):
        return language
    if script == _LATIN and len(text.split()) < _ENGLISH_WORDS:
        return language
    return next((tag for tag in others if _script(tag) == script), language)


def in_the_letters_of(text: str, lines: Sequence[str]) -> list[str]:
    """The `lines` written in the script of `text`; all of them when none is."""
    script = script_of(text)
    return [line for line in lines if script_of(line) == script] or list(lines)


__all__ = ["in_the_letters_of", "language_of", "script_of"]
