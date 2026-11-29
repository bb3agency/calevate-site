"""The numbers a passage writes in digits, for checking that a model kept every one.

A price, a time, a phone extension or a room count is the part of a business's words a model
must never change, and the part a caller asks about. Every writer that rewrites a business's
words (the teach box's sorting, a drafted answer, the English gloss) checks its output against
its input with these two functions rather than trusting the instruction "never change a
number". Comparison is by VALUE, so "09:00" holds the 9 that "9 am" says, "1,500" equals
"1500", and Telugu or Devanagari digits equal the same value in ASCII digits.
"""

from __future__ import annotations

import re
from typing import Final

#: A run of digits in any script (`\\d` is every Unicode decimal digit, and `int` reads them).
_DIGITS: Final = re.compile(r"\d+")


def _runs(text: str) -> list[str]:
    # Grouping commas go first, so the Indian "1,50,000" is one number and not three.
    return _DIGITS.findall(re.sub(r"(?<=\d),(?=\d)", "", text))


def figures(text: str) -> set[int]:
    """The numbers written in digits in `text`, by value."""
    return {int(run) for run in _runs(text)}


def missing_figures(source: str, written: str) -> list[str]:
    """The numbers of `source` that `written` does not hold, in source order, each once and in
    ASCII digits; empty when every number survived."""
    held = figures(written)
    out: list[str] = []
    for run in _runs(source):
        value = int(run)
        if value not in held and str(value) not in out:
            out.append(str(value))
    return out


__all__ = ["figures", "missing_figures"]
