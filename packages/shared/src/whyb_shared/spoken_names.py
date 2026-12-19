"""Names as the owner taught the voice to say them, in any text a voice is sent.

A name is found however its words are joined and whatever case they are in, and not inside a
longer word. A Telugu or Hindi suffix written against a name in English letters is no part of it,
so the taught form keeps the suffix.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from typing import Final

from whyb_shared.spoken_marks import INDIC_LETTER

#: What may stand between the words of a name as a line spells it: "Sri-Estates",
#: "Sri_Estates" and "Sri  Estates" are all "Sri Estates".
_GAP: Final = r"[\s\-\u2010-\u2015_.]+"
#: An Indian vowel sign is no `\w`, so a name in Indian letters is kept whole by its own rule.
_INDIC_OR_WORD: Final = r"[\w\u0900-\u0963\u0966-\u0D7F]"
#: Stands for a name while the rest of its sentence is worked on: Unicode keeps these for private
#: use, so no writing has them.
_FIRST_MARK: Final = 0xE000
_MARKS: Final = 0x1900

#: (the name as it is written, how it is said)
SaidName = tuple[str, str]


def _bare(name: str) -> str:
    """`name` as a pattern without its bounds; empty for one with no words."""
    return _GAP.join(re.escape(word) for word in re.split(_GAP, name.strip()) if word)


_BEGINS: Final = rf"(?<!{_INDIC_OR_WORD})"


def _ended(name: str) -> str:
    """`name` as a pattern that ends where the name does."""
    after = _INDIC_OR_WORD if INDIC_LETTER.search(name) else "[A-Za-z0-9_]"
    return rf"{_bare(name)}(?!{after})"


def name_pattern(name: str) -> re.Pattern[str] | None:
    return re.compile(_BEGINS + _ended(name), re.IGNORECASE) if _bare(name) else None


def _key(name: str) -> str:
    return " ".join(word for word in re.split(_GAP, name.strip()) if word).casefold()


def names_together(*lists: Iterable[SaidName]) -> list[SaidName]:
    """The lists as one, an earlier list's way of saying a name winning over a later one's."""
    held: dict[str, SaidName] = {}
    for names in lists:
        for word, said in names:
            if _bare(word) and said.strip():
                held.setdefault(_key(word), (word.strip(), said.strip()))
    return list(held.values())


class Names:
    """The names of one call."""

    def __init__(self, names: Sequence[SaidName]) -> None:
        held = sorted(names_together(names)[:_MARKS], key=lambda pair: len(pair[0]), reverse=True)
        self._said = [said for _, said in held]
        # Its first letter is looked for before any name is tried: a whole prompt goes through this
        # as a call opens, on the thread every other call is on.
        first = "".join({re.escape(_key(word)[0]) for word, _ in held})
        every = "|".join(f"({_ended(word)})" for word, _ in held)
        self._any = (
            re.compile(rf"(?=[{first}]){_BEGINS}(?:{every})", re.IGNORECASE) if held else None
        )

    def hold(self, text: str) -> str:
        """`text` with a mark in the place of each name, so that no rule for other words changes
        one; `put_back` says them."""
        if self._any is None:
            return text
        return self._any.sub(lambda found: chr(_FIRST_MARK + (found.lastindex or 1) - 1), text)

    def put_back(self, text: str) -> str:
        return re.sub(
            f"[{chr(_FIRST_MARK)}-{chr(_FIRST_MARK + _MARKS - 1)}]",
            lambda mark: self._of(mark[0]),
            text,
        )

    def _of(self, mark: str) -> str:
        at = ord(mark) - _FIRST_MARK
        return self._said[at] if at < len(self._said) else ""


__all__ = ["Names", "SaidName", "name_pattern", "names_together"]
